# GitHub UI Metadata & Release `v2.0.3` Pack

> Ready-to-paste fields for `github.com/erbaldo86/NK-Hub` and Release **`v2.0.3`** (`Core ABI 1.0.0-Generation`, `ADR-0001..ADR-0058`).

---

## 1. Repository `About` Description (`159` / `160` chars)

```text
Guardrails enforced by code for Google Antigravity 2.0: L0 routing, isolated lanes, -I -S security hooks, Win32 2PC, clean-room /validate, 1,208 passing tests.
```

## 2. GitHub Topics (`12`)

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
* **Title:** `NK Hub v2.0.3 — Hardening, Refreshed Visuals & CI Mirror Fix`
* **Website:** `https://github.com/erbaldo86/NK-Hub#readme`
* **Optional Asset:** `NK_Hub_OneClick_Package_v2.0.3.zip`

Build command (delete any previous ZIP in `scratch/` first so `release_packager.py` does not bundle the old archive):

```powershell
Remove-Item -ErrorAction SilentlyContinue scratch\NK_Hub_OneClick_Package_v2.0.3.zip
python -B -u scripts/nk_session_handoff.py --root . `
  --build-release-zip scratch/NK_Hub_OneClick_Package_v2.0.3.zip --json
```

---

## 4. Release Notes Markdown (Copy-Paste Body)

```markdown
## NK Hub `v2.0.3`

> **Core ABI:** `1.0.0-Generation` · **ADRs:** `ADR-0001..ADR-0058` · **by Kronos & Kairos**

### What changed

* **CI sandbox mirror fix (`ADR-0058`):** Added `LICENSE` to `_ROOT_FILES` and `docs` to `_MIRROR_DIRS` inside `scripts/_internal/nk_common/nvme_base_cache.py`, and extended `test_w2_project_layout_and_nested_tier_rules` in `tests/test_ws2_external_polyglot_e2e_fast.py` to assert both constants and verify `_copy_allowed_root_files` copies `LICENSE`. Isolated DAST and pytest sandboxes now mirror every file required by `ADR-0057`.
* **Refreshed dark/light visuals:** Replaced all six SVGs under `docs/assets/`, README badges (`flat-square`), and the `1280×640` GitHub social preview using a flat matte palette (`#13161B` / `#F1F0EF`, teal, indigo) and the `K & K` bicolor monogram with zero gradients or glows.
* **Updated bilingual showcase:** Refreshed `README.md` (EN), `README.it.md` (IT), and `nk_docs_and_setup/` mirrors while keeping all technical facts and links intact.
* **Hardening & cross-OS parity (`ADR-0045`, `ADR-0051..ADR-0056`):**
  * Split `write_gate_targets.py` out of `write_gate.py` (`793 -> 531` LOC, `0` cycles, `36/36` symbols re-exported).
  * Added defensive `acs_spike_match` fallback in `tensor_rsi/schemas.py`, `git config -e/--edit` blocking, `DOM-06` validator artifact indexing, bounded alias-graph hops in `ast_alias_guard.py`, and direct-stem priority in `value_matrix.py`.
  * Split `opengrep_runner.py` and `npm_audit_runner.py` out of `appsec_engine.py` (`923 -> 709` LOC) with `12/12` validated `opengrep v2.2.0` rules and `SEMGREP_SEND_METRICS=off`.
  * Fixed POSIX `EX-06` fallback parity and calibrated `ubuntu-latest` CI coverage budget to `<= 110.0s` (local NVMe remains `<= 60.0s`, Windows CI `<= 120.0s`).

### Verified metrics (Schema `v4.3`)

| Check | Result | Budget / Floor |
| :--- | :--- | :--- |
| **Grid-7 Suite** | **`1,208/1,208` green** (`G0:148, G1:172, G2:280, G3:140, G4:197, G5:127, G6:144`, `p0=13`) | `0` failed, `0` skipped |
| **Contracts & Test Files** | **`98/98`** (`C-001..C-098`) · `57` target files (`62` `.py` under `tests/`) | `100%` parity |
| **Statement / Branch / Combined Coverage** | **`92.63%`** / **`86.72%`** / **`90.91%`** | QBM floors `>= 92.46%` / `>= 86.22%` / `>= 90.64%` |
| **Local NVMe Full-Grid + Coverage** | **`41.06s`** | `<= 60.0s` |
| **CI Single-Run Budgets (`ci.yml`)** | `ubuntu-latest <= 110.0s` · `windows-latest <= 120.0s` | Single-run `--coverage` |
| **Scripts Inventory** | **`24` indexed** (`229` `.py` in `scripts/`, `0` Tarjan cycles) | Facades `<= 600` LOC, `_internal/` `800` warn / `1,200` hard |
| **`monkeypatch_density`** | **`0.4332`** recorded baseline | `<= 0.45` |
| **ADR Chain** | **`ADR-0001..ADR-0058`** (`58` ADRs) | `adr_engine.py --verify --check-invariants` |

### Install or upgrade

```bash
git clone https://github.com/erbaldo86/NK-Hub.git NK_Hub
cd NK_Hub
# Windows: .\nk_docs_and_setup\install.ps1
# Linux/macOS: bash ./nk_docs_and_setup/install.sh
```

Or extract **`NK_Hub_OneClick_Package_v2.0.3.zip`** attached below into your `<workspace>/` folder and run the installer for your OS.

### Verify your install

```bash
python -B -u scripts/nk_session_bootstrap.py --preflight check --check-only
python -B -u scripts/platform_runner.py --pytest-isolated
```
```

---

## 5. Social Preview (`1280×640` `P1`)

Rendered from `NK-Brand-Identity` self-hosted `.woff2` fonts (`Newsreader`, `IBM Plex Sans`, `IBM Plex Mono`, `Montserrat 500`) on flat matte Grafite Ossidiana (`#13161B`) with `64 px` safe margins and zero unpublished S.r.l. placeholders. Upload via **Settings → General → Social preview → Edit → Upload an image**.
