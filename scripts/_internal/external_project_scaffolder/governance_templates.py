# [ROLE]: Static governance rules, hook scripts, and workflow templates for external app scaffolds.
"""Template di governance NK-CodeShape-v4.0 per progetti esterni (app-repo-fullstack)."""

from __future__ import annotations

import json
from typing import Dict

__all__ = [
    "APP_AGENTS_MD",
    "CODE_SHAPE_RULE_MD",
    "FALLBACK_RUFF_TOML",
    "FALLBACK_VALIDATE_WORKFLOW_MD",
    "POST_TOOL_ADVISORY_HOOK_PY",
    "POST_TOOL_HOOKS_JSON",
    "build_app_governance_files",
]

_POST_TOOL_MATCHER = (
    "write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content|multi_edit"
)

FALLBACK_RUFF_TOML = (
    "line-length = 100\n"
    'target-version = "py312"\n\n'
    "[format]\n"
    'quote-style = "double"\n'
    'indent-style = "space"\n'
    'line-ending = "lf"\n\n'
    "[lint]\n"
    "select = [\n"
    '    "E401",\n'
    '    "E501",\n'
    '    "E701",\n'
    '    "E702",\n'
    '    "F401",\n'
    '    "F841",\n'
    '    "F811",\n'
    '    "C901",\n'
    '    "PLR0911",\n'
    '    "PLR0912",\n'
    '    "PLR0913",\n'
    '    "PLR0915",\n'
    '    "ERA001",\n'
    "]\n\n"
    "[lint.mccabe]\n"
    "max-complexity = 15\n\n"
    "[lint.pylint]\n"
    "max-args = 8\n"
    "max-branches = 12\n"
    "max-returns = 6\n"
    "max-statements = 50\n"
)

CODE_SHAPE_RULE_MD = (
    "---\n"
    "trigger: glob\n"
    'globs: "**/*.py, **/*.js, **/*.mjs, **/*.ts, **/*.tsx, **/*.css, **/tests/**"\n'
    'description: "Standard NK-DeepModule-v1 / ADR-0021, NK-CodeShape-v4.0 e igiene AST."\n'
    "---\n"
    "# Code Shape e Igiene (NK-DeepModule-v1 / ADR-0021)\n\n"
    "* Rispetta le bande di ruolo Python (`profile=app-repo-fullstack`, "
    "`ruff.toml` line-length `100`):\n"
    "  - `router`: max `450` righe / `28 KB`.\n"
    "  - `service`: max `600` righe / `36 KB`.\n"
    "  - `repo_domain`: max `600` righe / `44 KB`.\n"
    "  - `declarative` (verificato AST: `CC <= 3`, zero I/O, mai solo suffisso): "
    "soft `800` / hard `1000` righe, `44 KB`.\n"
    "  - `test`: warn `400` / hard `600` righe, `44 KB`.\n"
    "* Limiti per funzione: `CogC <= 15`, `CC <= 15` (warn `10`), `Nesting <= 4`, "
    "`Params <= 8` (warn `6`).\n"
    "* I cap frontend (JS/TS/CSS) e gli hash mirror vivono in `nk_project.json`.\n"
    "* Esegui sempre i gate sui file modificati prima della chiusura:\n"
    "  - `python -I -S -B tools/nk_code_shape.py --check --json`\n"
    "  - `ruff check --config ruff.toml <file.py...>`\n"
    "  - `ruff format --check --config ruff.toml <file.py...>`\n"
    "* Mantieni `tools/nk_code_shape.py` e `tools/nk_code_shape_metrics.py` fuori dalle "
    "immagini Docker (`.dockerignore`) e allineati con `nk_project.json`.\n"
    "* Vietati indent-golfing (`def f(): return 1`, `;`, indent non-PEP8), alias criptici "
    "di 1-2 caratteri e nomi test temporanei `test_w[0-9]*`, `test_ws[0-9]*`, `test_round[0-9]*`.\n"
    "* Aggiungi `# [ROLE]`, docstring e `__all__` ai moduli di produzione; "
    "evita accessi a simboli privati cross-package.\n"
)

APP_AGENTS_MD = (
    "---\n"
    "trigger: always_on\n"
    "---\n"
    "# Governance Progetto (`NK-CodeShape-v4.0` / `app-repo-fullstack`)\n\n"
    "* Regole dettagliate in `.agents/rules/code_shape_and_hygiene.md` e `nk_project.json`.\n"
    "* Bande backend Python (`ruff.toml`, line-length `100`): "
    "`router` `450/28KB`, `service` `600/36KB`, `repo_domain` `600/44KB`, "
    "`declarative` AST-verified (`CC <= 3`, zero I/O) `800-1000/44KB`, `test` `400/600/44KB`.\n"
    "* Limiti funzione: `CogC <= 15`, `CC <= 15` (warn `10`), `Nest <= 4`, "
    "`Params <= 8` (warn `6`).\n"
    "* Moduli produzione: header `# [ROLE]`, docstring e `__all__`; "
    "zero accessi privati cross-package.\n"
    "* Qualita codice: zero indent-golfing (`;`, tab, suite su `1` riga), zero alias opachi "
    "e zero test append-only (`test_w[0-9]*`, `test_ws[0-9]*`, `test_round[0-9]*`).\n"
    "* Gate locali obbligatori sui file modificati:\n"
    "  - `python -I -S -B tools/nk_code_shape.py --check --json`\n"
    "  - `ruff check --config ruff.toml <file.py...>` e "
    "`ruff format --check --config ruff.toml <file.py...>`\n"
    "  - `python -B -m pytest -q --tb=short --no-header --maxfail=3`\n"
    "* Audit post-scrittura: `.agents/workflows/validate.md` (`MAX_VALIDATE_ROUNDS = 3`).\n"
)

POST_TOOL_HOOKS_JSON = (
    json.dumps(
        {
            "PostToolUse": [
                {
                    "matcher": _POST_TOOL_MATCHER,
                    "hooks": [
                        {
                            "type": "command",
                            "command": "python -I -S -B hooks/code_shape_advisory.py",
                            "timeout": 5,
                        }
                    ],
                }
            ]
        },
        indent=2,
        ensure_ascii=True,
    )
    + "\n"
)

POST_TOOL_ADVISORY_HOOK_PY = (
    "# [ROLE]: Standalone PostToolUse NK-CodeShape-v4.0 advisory hook (-I -S -B, fail-open).\n"
    '"""Non-blocking PostToolUse code-shape advisory hook for scaffolded app repos."""\n\n'
    "from __future__ import annotations\n\n"
    "import json\n"
    "import os\n"
    "import stat\n"
    "import sys\n"
    "from pathlib import Path\n"
    "from typing import Any\n\n"
    '__all__ = ["evaluate_payload", "main"]\n'
    "_MAX_STDIN = 1_048_576\n"
    "_ROOT = Path(__file__).resolve().parents[2]\n"
    "_TOOLS = frozenset(\n"
    '    "write_file edit_file write_to_file replace_file_content "\n'
    '    "multi_replace_file_content multi_edit".split()\n'
    ")\n"
    "_KEYS = tuple(\n"
    '    "TargetFile target_file Path path file_path filePath "\n'
    '    "AbsolutePath absolute_path file target".split()\n'
    ")\n"
    '_LISTS = ("edits", "files", "targets", "changes", "operations", "patches")\n\n\n'
    "def _reparse(path: Path, root: Path = _ROOT) -> bool:\n"
    "    cur, lim = Path(os.path.abspath(str(path))), Path(os.path.abspath(str(root)))\n"
    "    while True:\n"
    "        try:\n"
    "            st = os.lstat(cur)\n"
    '            if cur.is_symlink() or (getattr(st, "st_file_attributes", 0) & 0x400):\n'
    "                return True\n"
    "        except FileNotFoundError:\n"
    "            pass\n"
    "        except OSError:\n"
    "            return True\n"
    "        if cur in (lim, cur.parent):\n"
    "            return False\n"
    "        cur = cur.parent\n\n\n"
    "def _read_json(path: Path, root: Path) -> dict[str, Any] | None:\n"
    "    try:\n"
    '        raw = None if _reparse(path, root) else json.loads(path.read_text("utf-8-sig"))\n'
    "    except (OSError, UnicodeDecodeError, ValueError):\n"
    "        return None\n"
    "    return raw if isinstance(raw, dict) else None\n\n\n"
    "def _bl_path(root: Path, raw: Any, safe_rel: Any) -> Path | None:\n"
    "    if raw is None or (isinstance(raw, str) and not raw.strip()):\n"
    '        return root / "nk_tracking/arch_baseline.json"\n'
    '    parts = raw.strip().replace("\\\\", "/").split("/") if isinstance(raw, str) else ["."]\n'
    '    if any(p.endswith((".", " ")) for p in parts):\n'
    "        return None\n"
    "    res = safe_rel(root, raw, _reparse)\n"
    "    return res if isinstance(res, Path) else None\n\n\n"
    "def _load_baseline(root: Path, safe_rel: Any) -> dict[str, Any] | None:\n"
    '    proj_p = root / "nk_project.json"\n'
    "    if _reparse(proj_p, root):\n"
    "        return None\n"
    "    proj = _read_json(proj_p, root) if proj_p.is_file() else {}\n"
    "    if proj is None:\n"
    "        return None\n"
    '    cfg = proj.get("code_shape")\n'
    '    raw = cfg.get("baseline") if isinstance(cfg, dict) else None\n'
    "    base = _bl_path(root, raw, safe_rel)\n"
    "    data = None if base is None else _read_json(base, root)\n"
    '    if data is not None and data.get("policy") == "NK-DeepModule-v1":\n'
    '        ok_sv = {"nk-code-shape-v3.1", "nk-code-shape-v4.0"}\n'
    '        return data if data.get("schema_version") in ok_sv else None\n'
    "    return data\n\n\n"
    "def _extract_args(payload: dict[str, Any]) -> dict[str, Any] | None:\n"
    '    raw_call = payload.get("tool_call") or payload.get("toolCall")\n'
    "    call = raw_call if isinstance(raw_call, dict) else {}\n"
    '    name = payload.get("tool_name") or payload.get("toolName") or call.get("name")\n'
    "    if not isinstance(name, str) or name.strip().lower() not in _TOOLS:\n"
    "        return None\n"
    "    for src in (payload, call):\n"
    '        for key in ("tool_input", "toolInput", "arguments", "args", "input"):\n'
    "            if isinstance(val := src.get(key), dict):\n"
    "                return val\n"
    "    return None\n\n\n"
    "def _item_paths(ent: Any) -> list[str]:\n"
    "    if isinstance(ent, str):\n"
    "        return [ent.strip()]\n"
    "    if isinstance(ent, dict):\n"
    "        return [ent[k].strip() for k in _KEYS if isinstance(ent.get(k), str)]\n"
    "    return []\n\n\n"
    "def _extract_paths(box: dict[str, Any]) -> list[str]:\n"
    "    out = _item_paths(box)\n"
    "    for lk in _LISTS:\n"
    "        items = box.get(lk)\n"
    "        for ent in items if isinstance(items, list) else ():\n"
    "            out.extend(_item_paths(ent))\n"
    '    return [p for p in dict.fromkeys(out) if p and "\\x00" not in p]\n\n\n'
    "def _confined_py(raw: str, root: Path) -> Path | None:\n"
    '    is_drv = raw[1:3] in (":\\\\", ":/") and raw[0].isascii() and raw[0].isalpha()\n'
    '    if raw.startswith(("\\\\\\\\", "//")) or ":" in (raw[2:] if is_drv else raw):\n'
    "        return None\n"
    "    src = str(raw if os.path.isabs(raw) else root / raw)\n"
    "    tgt = Path(os.path.normpath(os.path.abspath(src)))\n"
    '    nr = os.path.normcase(os.path.normpath(os.path.abspath(str(root)))).rstrip("\\\\/")\n'
    "    in_r = os.path.normcase(str(tgt)).startswith(nr + os.sep)\n"
    '    return tgt if in_r and tgt.suffix.lower() == ".py" else None\n\n\n'
    "def _check_one(cs: Any, base: dict[str, Any] | None, root: Path, raw: str) -> str:\n"
    "    tgt = _confined_py(raw, root)\n"
    "    if tgt is None or _reparse(tgt, root):\n"
    '        return ""\n'
    "    try:\n"
    "        resolved = tgt.resolve()\n"
    "        if not resolved.is_relative_to(root):\n"
    '            return ""\n'
    '        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)\n'
    '        with os.fdopen(os.open(tgt, flags), "rb") as fh:\n'
    "            st = os.fstat(fh.fileno())\n"
    "            if not stat.S_ISREG(st.st_mode) or st.st_size > 262144:\n"
    '                return ""\n'
    "            buf = fh.read(262145)\n"
    "        if len(buf) > 262144:\n"
    '            return ""\n'
    '        src, rel = buf.decode("utf-8-sig"), resolved.relative_to(root).as_posix()\n'
    "    except (OSError, UnicodeDecodeError):\n"
    '        return ""\n'
    '    rep = cs.evaluate_file_shape(rel, src, profile="app-repo-fullstack")\n'
    '    rep["bytes"] = len(buf)\n'
    "    rat = cs.evaluate_baseline_ratchet\n"
    '    hits = rep["violations"] if base is None else rat(rep, base)["regressions"]\n'
    "    parts = [f\"{h.get('rule_id', 'CS')}:{h.get('message', '')}\" for h in hits[:3]]\n"
    '    msg = "; ".join(parts)\n'
    '    return f"Write succeeded ({rel}). [SHAPE-ADVISORY] {msg}" if hits else ""\n\n\n'
    "def evaluate_payload(payload: dict[str, Any], repo_root: Path = _ROOT) -> dict[str, Any]:\n"
    '    """Evaluate modified .py files against NK-CodeShape-v4.0 without blocking writes."""\n'
    '    if payload.get("error") not in (None, False) or (box := _extract_args(payload)) is None:\n'
    "        return {}\n"
    '    root, tools = repo_root.resolve(), repo_root.resolve() / "tools"\n'
    '    pair = ("nk_code_shape.py", "nk_code_shape_metrics.py")\n'
    "    if any(_reparse(tools / fn, root) or not (tools / fn).is_file() for fn in pair):\n"
    "        return {}\n"
    "    if str(tools) not in sys.path:\n"
    "        sys.path.insert(0, str(tools))\n"
    "    import nk_code_shape as cs  # type: ignore[import-not-found]\n"
    "    from nk_code_shape_metrics import validate_safe_rel_path"
    "  # type: ignore[import-not-found]\n\n"
    "    base = _load_baseline(root, validate_safe_rel_path)\n"
    "    msgs = (_check_one(cs, base, root, raw) for raw in _extract_paths(box))\n"
    '    return next(({"overwriteResult": msg} for msg in msgs if msg), {})\n\n\n'
    "def main() -> int:\n"
    '    """Read PostToolUse JSON from stdin and emit ASCII advisory JSON with exit code 0."""\n'
    "    try:\n"
    '        buf = getattr(sys.stdin, "buffer", None)\n'
    "        if buf is not None:\n"
    "            raw_b = buf.read(_MAX_STDIN + 1)\n"
    '            raw = "" if len(raw_b) > _MAX_STDIN else raw_b.decode("utf-8")\n'
    "        else:\n"
    "            raw_s = sys.stdin.read(_MAX_STDIN + 1)\n"
    '            raw = "" if len(raw_s.encode("utf-8")) > _MAX_STDIN else raw_s\n'
    "        data = json.loads(raw) if raw else None\n"
    "        res = evaluate_payload(data) if isinstance(data, dict) else {}\n"
    "    except Exception:\n"
    "        res = {}\n"
    "    print(json.dumps(res, ensure_ascii=True))\n"
    "    return 0\n\n\n"
    'if __name__ == "__main__":\n'
    "    raise SystemExit(main())\n"
)

FALLBACK_VALIDATE_WORKFLOW_MD = (
    "---\n"
    "name: validate\n"
    "description: Validazione post-scrittura in sola lettura per app-repo-fullstack.\n"
    "---\n"
    "# Workflow `/validate` (`app-repo-fullstack`)\n\n"
    "## Guardrail Deterministici Anti-Deriva (`ADR-2`)\n"
    "1. **Tetto massimo di round (`MAX_VALIDATE_ROUNDS = 3`):** "
    "Esegui al massimo `R1`, `R2` e `R3`; poi scatta `STOP_AND_ESCALATE` verso umano.\n"
    "2. **Tagging obbligatorio del perimetro (`IN_SCOPE` vs `PRE_EXISTING_DEFERRED`):** "
    "Marca ogni rilievo prima del report finale; non patchare superfici fuori perimetro.\n"
    "3. **Gate CI pre-round obbligatorio (prima di `R2` e `R3`):**\n"
    "   * `ruff check --config ruff.toml` (`0` errori sui `.py` modificati) e "
    "`ruff format --check --config ruff.toml`.\n"
    "   * `python -I -S -B tools/nk_code_shape.py --check --json` (`0` regressioni; "
    "nessun override su `nk_tracking/arch_baseline.json` senza decisione esplicita).\n"
    "   * `python -B -m pytest -q --tb=short --no-header --maxfail=3`.\n"
    "4. **Tripwire di escalation governance:** "
    "Piu di `2` override di governance nella stessa sessione richiedono approvazione umana.\n"
)


def build_app_governance_files(*, validate_workflow_md: str | None = None) -> Dict[str, str]:
    """Restituisce i file .agents/ di governance NK-CodeShape-v4.0 per app esterne."""
    wf = FALLBACK_VALIDATE_WORKFLOW_MD if validate_workflow_md is None else validate_workflow_md
    return {
        ".agents/AGENTS.md": APP_AGENTS_MD,
        ".agents/hooks.json": POST_TOOL_HOOKS_JSON,
        ".agents/hooks/code_shape_advisory.py": POST_TOOL_ADVISORY_HOOK_PY,
        ".agents/rules/code_shape_and_hygiene.md": CODE_SHAPE_RULE_MD,
        ".agents/workflows/validate.md": wf,
    }
