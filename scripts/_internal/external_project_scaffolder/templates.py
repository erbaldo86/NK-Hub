# [ROLE]: Deterministic template and code-shape mirror builders for external NK app scaffolds.
"""Template builders deterministici per progetti esterni (python, node-ts, fullstack)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from _internal.nk_common import VERSION
from _internal.nk_common.project_layout import _VALID_TEMPLATES as VALID_TEMPLATES

SCAFFOLDER_VERSION: str = VERSION

PACKAGE_INIT_TARGETS: Tuple[str, ...] = (
    "src/__init__.py",
    "src/core/__init__.py",
    "src/engine/__init__.py",
    "src/api/__init__.py",
    "src/ui/__init__.py",
    "tests/__init__.py",
)

_FULLSTACK_INIT_TARGETS: Tuple[str, ...] = (
    "backend/src/__init__.py",
    "backend/src/core/__init__.py",
    "backend/src/api/__init__.py",
    "backend/tests/__init__.py",
)

_COMMON_DIRS: Tuple[str, ...] = (
    ".staging",
    ".agents/rules",
    "nk_genome",
    "nk_tracking",
    "nk_tracking/reports_and_briefs",
    "tools",
)

_TEMPLATE_DIRS: Dict[str, Tuple[str, ...]] = {
    "python": (
        *_COMMON_DIRS,
        "src",
        "src/core",
        "src/engine",
        "src/api",
        "src/ui",
        "src/ui/templates",
        "src/ui/static",
        "tests",
    ),
    "node-ts": (*_COMMON_DIRS, "src", "tests"),
    "fullstack": (
        *_COMMON_DIRS,
        "backend",
        "backend/src",
        "backend/src/core",
        "backend/src/api",
        "backend/tests",
        "frontend",
        "frontend/src",
    ),
}

_TEMPLATE_LAYOUT: Dict[str, Tuple[Optional[str], Optional[str]]] = {
    "python": ("src", None),
    "node-ts": (None, "."),
    "fullstack": ("backend/src", "frontend"),
}

_CODE_SHAPE_SCHEMA_VERSION = "nk-code-shape-v3.1"
_CODE_SHAPE_PROFILE = "app-repo"
_RUFF_PRESET_REL = "nk_genome/configs/presets/ruff_nk_v3.toml"
_CODE_SHAPE_MIRRORS: Tuple[Tuple[str, str], ...] = (
    ("tools/nk_code_shape.py", "scripts/_internal/nk_common/code_shape.py"),
    ("tools/nk_code_shape_metrics.py", "scripts/_internal/nk_common/code_shape_metrics.py"),
)

_FALLBACK_RUFF_TOML = (
    "line-length = 100\n"
    'target-version = "py311"\n\n'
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

_EDITORCONFIG = (
    "root = true\n\n"
    "[*]\n"
    "charset = utf-8\n"
    "end_of_line = lf\n"
    "insert_final_newline = true\n"
    "trim_trailing_whitespace = true\n"
    "max_line_length = 100\n\n"
    "[*.py]\n"
    "indent_style = space\n"
    "indent_size = 4\n\n"
    "[*.{js,mjs,jsx,ts,tsx,json,yml,yaml,css}]\n"
    "indent_style = space\n"
    "indent_size = 2\n"
)

_DOCKERIGNORE = (
    "tools/\n"
    ".staging/\n"
    ".agents/\n"
    "tests/\n"
    ".ruff_cache/\n"
    ".mypy_cache/\n"
    "nk_tracking/\n"
    ".git/\n"
    "__pycache__/\n"
    "*.py[cod]\n"
    ".pytest_cache/\n"
    ".venv/\n"
    "node_modules/\n"
    ".env\n"
)

_CODE_SHAPE_RULE_MD = (
    "---\n"
    "trigger: glob\n"
    'globs: "**/*.py, **/*.js, **/*.mjs, **/*.ts, **/*.tsx, **/*.css, **/tests/**"\n'
    'description: "Standard NK-DeepModule-v1 / ADR-0021, NK-CodeShape-v3.1 e igiene AST."\n'
    "---\n"
    "# Code Shape e Igiene (NK-DeepModule-v1 / ADR-0021)\n\n"
    "* Rispetta le bande di ruolo Python (`profile=app-repo`, `ruff.toml` line-length `100`):\n"
    "  - `router`: max `450` righe / `28 KB`.\n"
    "  - `service`: max `600` righe / `36 KB`.\n"
    "  - `repo_domain`: max `600` righe / `44 KB`.\n"
    "  - `declarative` (verificato AST: `CC <= 3`, zero I/O, mai solo suffisso): "
    "soft `800` / hard `1000` righe, `44 KB`.\n"
    "  - `test`: warn `400` / hard `600` righe, `44 KB`.\n"
    "* Limiti per funzione: `CogC <= 15`, `CC <= 15` (warn `10`), `Nesting <= 4`, "
    "`Params <= 8` (warn `6`).\n"
    "* I cap frontend (JS/TS/CSS) e gli hash mirror vivono in `nk_project.json`.\n"
    "* Esegui sempre il gate AST standalone prima della chiusura:\n"
    "  `python -I -S -B tools/nk_code_shape.py --check --profile app-repo`\n"
    "* Mantieni `tools/nk_code_shape.py` e `tools/nk_code_shape_metrics.py` fuori dalle "
    "immagini Docker (`.dockerignore`) e allineati con `nk_project.json`.\n"
    "* Vietati indent-golfing (`def f(): return 1`, `;`, indent non-PEP8), alias criptici "
    "di 1-2 caratteri e nomi test temporanei `test_w[0-9]*`, `test_ws[0-9]*`, `test_round[0-9]*`.\n"
    "* Aggiungi `# [ROLE]`, docstring e `__all__` ai moduli di produzione; "
    "evita accessi a simboli privati cross-package.\n"
)

_PYTHON_REQS = (
    "fastapi>=0.111.0,<1.0.0\n"
    "uvicorn>=0.30.0,<1.0.0\n"
    "pydantic>=2.7.0,<3.0.0\n"
    "httpx>=0.27.0,<1.0.0\n"
    "pytest>=8.2.0,<10.0.0\n"
    "pytest-asyncio>=0.23.0,<1.0.0\n"
)

_PYTEST_INI = (
    "[pytest]\n"
    "pythonpath = .\n"
    "testpaths = tests\n"
    "python_files = test_*.py\n"
    "python_classes = Test*\n"
    "python_functions = test_*\n"
    "markers =\n"
    "    nk_trace(req_id): Collegamento tracciabile verso un requisito intake\n"
    "filterwarnings =\n"
    "    ignore::DeprecationWarning\n"
)

_AST_PURITY_TEST = (
    '"""AST syntax purity, code-shape mirror parity, and standalone shape gate."""\n\n'
    "import ast\n"
    "import hashlib\n"
    "import json\n"
    "import subprocess\n"
    "import sys\n"
    "from pathlib import Path\n\n"
    "ROOT = Path(__file__).resolve().parent.parent\n\n\n"
    "def _sha256_lf(path: Path) -> str:\n"
    '    raw = path.read_bytes().replace(b"\\r\\n", b"\\n").replace(b"\\r", b"\\n")\n'
    "    return hashlib.sha256(raw).hexdigest()\n\n\n"
    "def test_ast_syntax_purity() -> None:\n"
    '    src_dir = ROOT / "src" if (ROOT / "src").exists() else ROOT\n'
    '    py_files = list(src_dir.rglob("*.py"))\n'
    '    assert len(py_files) > 0, "Source files must exist"\n'
    "    for py_file in py_files:\n"
    '        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))\n'
    '        assert tree is not None, f"Failed parsing {py_file}"\n\n\n'
    "def test_code_shape_mirror_parity_and_gate() -> None:\n"
    '    meta = json.loads((ROOT / "nk_project.json").read_text(encoding="utf-8"))\n'
    '    mirrors = meta["code_shape"]["mirror_sha256"]\n'
    '    for rel in ("tools/nk_code_shape.py", "tools/nk_code_shape_metrics.py"):\n'
    "        target = ROOT / rel\n"
    '        assert target.is_file(), f"Missing {rel}"\n'
    '        assert _sha256_lf(target) == mirrors[rel], f"SHA-256 mismatch: {rel}"\n'
    '    tool = str(ROOT / "tools" / "nk_code_shape.py")\n'
    '    cmd = [sys.executable, "-I", "-S", "-B", tool, "--check", "--profile", "app-repo"]\n'
    '    cmd.extend(["--root", str(ROOT)])\n'
    "    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=30)\n"
    "    assert proc.returncode == 0, proc.stderr or proc.stdout\n"
    '    assert json.loads(proc.stdout)["ok"] is True\n'
)

_BACKEND_HEALTH_TEST = (
    '"""Smoke test iniziale backend."""\n\n'
    "import ast\n"
    "from pathlib import Path\n\n"
    "def test_backend_health() -> None:\n"
    "    src_dir = Path(__file__).resolve().parent.parent / 'src'\n"
    "    py_files = list(src_dir.rglob('*.py'))\n"
    "    assert len(py_files) > 0\n"
    "    for py_file in py_files:\n"
    "        ast.parse(py_file.read_text(encoding='utf-8'), filename=str(py_file))\n"
)


def _detect_runtime_roots(module_file: Optional[Path] = None) -> Tuple[Path, Optional[Path]]:
    """Individua Hub root ed eventuale lane root solo quando in runtime staging."""
    resolved = Path(module_file or __file__).resolve()
    lower_parts = [part.lower() for part in resolved.parts]
    if ".staging" in lower_parts:
        stg_idx = lower_parts.index(".staging")
        hub_root = Path(*resolved.parts[:stg_idx]) if stg_idx else resolved.parent
        tail = resolved.parts[stg_idx + 1 :]
        if len(tail) > 1 and tail[0].lower() == "lanes":
            return hub_root, hub_root / ".staging" / tail[0] / tail[1]
        return hub_root, hub_root / ".staging"
    anchor = next(
        (anc.parent for anc in (resolved, *resolved.parents) if anc.name == "scripts"),
        resolved.parent,
    )
    return anchor, None


def _normalize_lf_bytes(raw: bytes) -> bytes:
    """Normalizza CRLF e CR isolati a LF per parita SHA-256 cross-platform."""
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _sha256_lf_text(text: str) -> str:
    """Calcola SHA-256 esadecimale del testo UTF-8 normalizzato a LF."""
    return hashlib.sha256(_normalize_lf_bytes(text.encode("utf-8"))).hexdigest()


def _resolve_hub_text_lf(
    rel_path: str, hub_root: Optional[Path] = None, *, fallback_to_runtime: bool = True
) -> Optional[str]:
    """Legge un file sorgente dalla Hub root normalizzato a LF."""
    detected_hub, detected_lane = _detect_runtime_roots()
    eff_hub = Path(hub_root).resolve() if hub_root is not None else detected_hub
    candidates = []
    if detected_lane is not None and eff_hub == detected_hub:
        candidates.append(detected_lane)
    candidates.append(eff_hub)
    if fallback_to_runtime and eff_hub != detected_hub:
        if detected_lane is not None:
            candidates.append(detected_lane)
        candidates.append(detected_hub)
    for base in candidates:
        cand = base / rel_path
        if cand.is_file():
            return _normalize_lf_bytes(cand.read_bytes()).decode("utf-8")
    return None


def _load_code_shape_mirrors(hub_root: Optional[Path] = None) -> Dict[str, str]:
    """Carica i mirror LF di code_shape e code_shape_metrics dalla Hub root."""
    mirrors: Dict[str, str] = {}
    for dest_rel, src_rel in _CODE_SHAPE_MIRRORS:
        text = _resolve_hub_text_lf(src_rel, hub_root, fallback_to_runtime=True)
        if text is None:
            raise FileNotFoundError(f"Sorgente code-shape mancante: '{src_rel}'")
        mirrors[dest_rel] = text
    return mirrors


def _load_ruff_toml(hub_root: Optional[Path] = None) -> str:
    """Legge il preset ruff_nk_v3.toml da Hub root con fallback identico."""
    loaded = _resolve_hub_text_lf(_RUFF_PRESET_REL, hub_root, fallback_to_runtime=False)
    return loaded if loaded is not None else _FALLBACK_RUFF_TOML


def build_arch_baseline_json() -> str:
    """Genera il contenuto JSON iniziale per nk_tracking/arch_baseline.json."""
    payload = {
        "schema_version": _CODE_SHAPE_SCHEMA_VERSION,
        "profile": _CODE_SHAPE_PROFILE,
        "files": {},
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def build_baseline_json(project_name: str, template: str = "python") -> str:
    """Genera il contenuto JSON iniziale per nk_tracking/quality_baseline.json."""
    if template not in VALID_TEMPLATES:
        raise ValueError(f"Template non valido: '{template}'. Attesi: {VALID_TEMPLATES}")
    is_node = template == "node-ts"
    init_tests, init_pass_pct = (0, 0.0) if is_node else (1, 100.0)
    payload = {
        "_version": SCAFFOLDER_VERSION,
        "schema_version": 4,
        "project_profile": "external_app",
        "template": template,
        "project_name": project_name,
        "unit_tests_total": init_tests,
        "metrics": {
            "unit_tests_total": {"value": init_tests, "direction": "higher_is_better"},
            "unit_tests_pass_pct": {"value": init_pass_pct, "direction": "higher_is_better"},
            "sast_critical_violations": {"value": 0, "direction": "lower_is_better"},
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _build_project_meta_fields(
    data_isolation: Optional[str],
    ux_mode: Optional[str],
    intake_spec: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    eff_iso = str(data_isolation or "multi_user_rbac").strip() or "multi_user_rbac"
    eff_ux = str(ux_mode or "vibe").strip().lower() or "vibe"
    extra: Dict[str, Any] = {
        "schema_version": 2 if isinstance(intake_spec, dict) else 1,
        "data_isolation": eff_iso,
        "ux_mode": eff_ux,
    }
    if isinstance(intake_spec, dict):
        extra["intake_spec"] = intake_spec
    return extra


def build_nk_project_json(
    project_name: str,
    template: str = "python",
    *,
    data_isolation: Optional[str] = None,
    ux_mode: Optional[str] = None,
    intake_spec: Optional[Dict[str, Any]] = None,
    hub_root: Optional[Path] = None,
) -> str:
    """Genera nk_project.json con layout, isolamento, profilo UX e metadati code_shape."""
    if template not in _TEMPLATE_LAYOUT:
        raise ValueError(f"Template non valido: '{template}'. Attesi: {VALID_TEMPLATES}")
    backend_dir, frontend_dir = _TEMPLATE_LAYOUT[template]
    meta = _build_project_meta_fields(data_isolation, ux_mode, intake_spec)
    mirrors = _load_code_shape_mirrors(hub_root)
    payload: Dict[str, Any] = {
        "schema_version": meta["schema_version"],
        "name": project_name,
        "template": template,
        "backend_dir": backend_dir,
        "frontend_dir": frontend_dir,
        "data_isolation": meta["data_isolation"],
        "ux_mode": meta["ux_mode"],
        "code_shape": {
            "schema_version": _CODE_SHAPE_SCHEMA_VERSION,
            "profile": _CODE_SHAPE_PROFILE,
            "mirror_sha256": {dest: _sha256_lf_text(body) for dest, body in mirrors.items()},
        },
    }
    if "intake_spec" in meta:
        payload["intake_spec"] = meta["intake_spec"]
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _build_node_package_json(project_name: str, *, with_react: bool = False) -> str:
    deps = {"react": "^19.0.0"} if with_react else {}
    dev_deps: Dict[str, str] = {"typescript": "^5.5.0", "vitest": "^2.0.0"}
    if with_react:
        dev_deps["@types/react"] = "^19.0.0"
    payload = {
        "name": project_name.lower().replace(" ", "-"),
        "version": "0.1.0",
        "private": True,
        "scripts": {"test": "vitest run", "typecheck": "tsc --noEmit"},
        **({"dependencies": deps} if deps else {}),
        "devDependencies": dev_deps,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _build_tsconfig_json(*, include: Tuple[str, ...], jsx: bool = False) -> str:
    co: Dict[str, object] = {
        "target": "ES2022",
        "module": "ESNext",
        "moduleResolution": "Bundler",
        "strict": True,
        "noEmit": True,
    }
    if jsx:
        co["jsx"] = "react-jsx"
    payload = {"compilerOptions": co, "include": list(include)}
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def build_static_project_templates(
    project_name: str,
    target_dir: Path,
    template: str = "python",
    *,
    data_isolation: Optional[str] = None,
    ux_mode: Optional[str] = None,
    intake_spec: Optional[Dict[str, Any]] = None,
    hub_root: Optional[Path] = None,
) -> Dict[str, str]:
    """Restituisce i file statici e sorgenti iniziali per il template esterno richiesto."""
    if template not in VALID_TEMPLATES:
        raise ValueError(f"Template non valido: '{template}'. Attesi: {VALID_TEMPLATES}")
    gitignore = (
        "__pycache__/\n*.py[cod]\n.pytest_cache/\nnode_modules/\ndist/\n.staging/\n*.log\n.env\n"
    )
    readme = (
        f"# {project_name}\n\n"
        f"Progetto esterno inizializzato con NK Hub Generation {SCAFFOLDER_VERSION} "
        f"(Pentad Sovrana 4+1, template={template}).\n"
        f"Percorso: `{target_dir}`\n"
    )
    mirrors = _load_code_shape_mirrors(hub_root)
    files: Dict[str, str] = {
        ".staging/.gitkeep": "",
        "nk_tracking/quality_baseline.json": build_baseline_json(project_name, template=template),
        "nk_tracking/arch_baseline.json": build_arch_baseline_json(),
        "nk_project.json": build_nk_project_json(
            project_name,
            template=template,
            data_isolation=data_isolation,
            ux_mode=ux_mode,
            intake_spec=intake_spec,
            hub_root=hub_root,
        ),
        "ruff.toml": _load_ruff_toml(hub_root),
        ".editorconfig": _EDITORCONFIG,
        ".dockerignore": _DOCKERIGNORE,
        ".agents/rules/code_shape_and_hygiene.md": _CODE_SHAPE_RULE_MD,
        ".gitignore": gitignore,
        "README.md": readme,
        **mirrors,
    }
    if template == "python":
        files.update(
            {
                "requirements.txt": _PYTHON_REQS,
                "pytest.ini": _PYTEST_INI,
                "tests/test_ast_purity.py": _AST_PURITY_TEST,
            }
        )
    elif template == "node-ts":
        files.update(
            {
                "package.json": _build_node_package_json(project_name),
                "tsconfig.json": _build_tsconfig_json(include=("src", "tests")),
                "src/index.ts": 'export function health(): string {\n  return "ok";\n}\n',
                "tests/index.test.ts": (
                    'import { describe, expect, it } from "vitest";\n'
                    'import { health } from "../src/index";\n\n'
                    'describe("health", () => {\n'
                    '  it("returns ok", () => {\n'
                    '    expect(health()).toBe("ok");\n'
                    "  });\n"
                    "});\n"
                ),
            }
        )
    else:
        files.update(
            {
                "backend/requirements.txt": _PYTHON_REQS,
                "backend/pytest.ini": _PYTEST_INI,
                "backend/tests/test_health.py": _BACKEND_HEALTH_TEST,
                "frontend/package.json": _build_node_package_json(project_name, with_react=True),
                "frontend/tsconfig.json": _build_tsconfig_json(include=("src",), jsx=True),
                "frontend/src/App.tsx": 'export function App() {\n  return "ok";\n}\n',
            }
        )
    return files


def build_pentad_genome_templates(project_name: str) -> Dict[str, str]:
    """Genera i template della Pentad Sovrana 4+1 per la cartella nk_genome/."""
    return {
        "concept_map.md": (
            f"# Concept Map: {project_name}\n\nVisione architetturale della Pentad Sovrana 4+1.\n"
        ),
        "structural_tree.md": (
            f"# Structural Tree: {project_name}\n\nAlbero strutturale DDD del progetto.\n"
        ),
        "implementation_plan.md": (
            f"# Implementation Plan: {project_name}\n\nPiano esecutivo atomico.\n"
        ),
        "repo_map.md": f"# Repo Map: {project_name}\n\nMappa AST del repository.\n",
        "PATCH_NOTES.md": (
            f"# Patch Notes SSOT: {project_name}\n\n"
            "Registro cronologico delle modifiche verificate.\n"
        ),
    }


def build_package_init_content(project_name: str) -> str:
    """Genera il contenuto standard per i file __init__.py del progetto."""
    return (
        f'"""{project_name}: Progetto esterno NK Hub Generation {SCAFFOLDER_VERSION}."""\n\n'
        "import sys\n\n"
        "if hasattr(sys.stdout, 'reconfigure'):\n"
        "    try:\n"
        "        sys.stdout.reconfigure(encoding='utf-8', errors='replace')\n"
        "        sys.stderr.reconfigure(encoding='utf-8', errors='replace')\n"
        "    except Exception:\n"
        "        pass\n\n"
        '__version__ = "0.1.0"\n'
    )


def build_template_spec(
    project_name: str,
    target_dir: Path,
    template: str = "python",
    *,
    data_isolation: Optional[str] = None,
    ux_mode: Optional[str] = None,
    intake_spec: Optional[Dict[str, Any]] = None,
    hub_root: Optional[Path] = None,
) -> Tuple[Tuple[str, ...], Dict[str, str], Tuple[str, ...]]:
    """Restituisce (dirs, files_map, init_targets) per il template richiesto."""
    if template not in VALID_TEMPLATES:
        raise ValueError(f"Template non valido: '{template}'. Attesi: {VALID_TEMPLATES}")
    init_targets: Tuple[str, ...] = (
        PACKAGE_INIT_TARGETS
        if template == "python"
        else (_FULLSTACK_INIT_TARGETS if template == "fullstack" else ())
    )
    static_files = build_static_project_templates(
        project_name,
        target_dir,
        template=template,
        data_isolation=data_isolation,
        ux_mode=ux_mode,
        intake_spec=intake_spec,
        hub_root=hub_root,
    )
    return _TEMPLATE_DIRS[template], static_files, init_targets


__all__ = [
    "PACKAGE_INIT_TARGETS",
    "SCAFFOLDER_VERSION",
    "VALID_TEMPLATES",
    "build_arch_baseline_json",
    "build_baseline_json",
    "build_nk_project_json",
    "build_package_init_content",
    "build_pentad_genome_templates",
    "build_static_project_templates",
    "build_template_spec",
]
