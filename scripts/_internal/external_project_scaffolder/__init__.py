# -*- coding: utf-8 -*-
"""Pacchetto interno unificato per template, guardie e CLI di external_project_scaffolder."""

from __future__ import annotations

import argparse
import json
import os
import pkgutil
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from _internal.nk_common import (
    VERSION,
    resolve_facade_attr,
    resolve_facade_workspace_root,
)
from _internal.nk_common.io import atomic_write_text, is_reparse_entry
from _internal.nk_common.paths import (
    is_nk_proget_online_path,
    reconfigure_streams,
    resolve_nk_proget_roots,
)

__path__ = pkgutil.extend_path(__path__, __name__)

__all__ = (
    "ExternalProjectScaffolder",
    "PACKAGE_INIT_TARGETS",
    "SCAFFOLDER_VERSION",
    "_FACADE_MOD_NAMES",
    "_INTERNAL_PKG_DIR",
    "_build_cli_parser",
    "_facade_attr",
    "_is_symlink_or_reparse",
    "_resolve_default_external_root",
    "_scripts_dir",
    "_workspace_root",
    "build_baseline_json",
    "build_package_init_content",
    "build_pentad_genome_templates",
    "build_static_project_templates",
    "main",
    "reconfigure_streams",
)

_INTERNAL_PKG_DIR = Path(__file__).resolve().parent
_scripts_dir = _INTERNAL_PKG_DIR.parent.parent
_workspace_root = Path(resolve_facade_workspace_root(str(_scripts_dir / "__init__.py")))
_FACADE_MOD_NAMES: Tuple[str, ...] = (
    "external_project_scaffolder",
    "scripts.external_project_scaffolder",
)

SCAFFOLDER_VERSION: str = VERSION

PACKAGE_INIT_TARGETS: Tuple[str, ...] = (
    "src/__init__.py",
    "src/core/__init__.py",
    "src/engine/__init__.py",
    "src/api/__init__.py",
    "src/ui/__init__.py",
    "tests/__init__.py",
)

_SCAFFOLD_DIR_RELS: Tuple[str, ...] = (
    ".staging",
    "nk_genome",
    "nk_tracking",
    "nk_tracking/reports_and_briefs",
    "src",
    "src/core",
    "src/engine",
    "src/api",
    "src/ui",
    "src/ui/templates",
    "src/ui/static",
    "tests",
    "scripts",
)

_STATIC_WRITE_KEYS: Tuple[str, ...] = (
    ".staging/.gitkeep",
    "nk_tracking/quality_baseline.json",
    "requirements.txt",
    "pytest.ini",
    ".gitignore",
    "README.md",
)


def _facade_attr(attr_name: str, default: Any) -> Any:
    """Delega la risoluzione facciata a nk_common.resolve_facade_attr."""
    return resolve_facade_attr(_FACADE_MOD_NAMES, attr_name, default)


def _is_symlink_or_reparse(path_obj: Path) -> bool:
    """Rileva symlink o reparse point Win32 delegando a nk_common.io.is_reparse_entry."""
    return is_reparse_entry(path_obj)


def build_baseline_json(project_name: str) -> str:
    """Genera il contenuto JSON iniziale per nk_tracking/quality_baseline.json."""
    payload = {
        "_version": SCAFFOLDER_VERSION,
        "project_name": project_name,
        "metrics": {
            "unit_tests_total": {"value": 1, "direction": "higher_is_better"},
            "unit_tests_pass_pct": {"value": 100.0, "direction": "higher_is_better"},
            "sast_critical_violations": {"value": 0, "direction": "lower_is_better"},
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def build_static_project_templates(project_name: str, target_dir: Path) -> Dict[str, str]:
    """Restituisce i file statici di configurazione del progetto esterno."""
    req_content = (
        "fastapi>=0.111.0,<1.0.0\n"
        "uvicorn>=0.30.0,<1.0.0\n"
        "pydantic>=2.7.0,<3.0.0\n"
        "httpx>=0.27.0,<1.0.0\n"
        "pytest>=8.2.0,<10.0.0\n"
        "pytest-asyncio>=0.23.0,<1.0.0\n"
    )
    pytest_ini_content = (
        "[pytest]\n"
        "testpaths = tests\n"
        "python_files = test_*.py\n"
        "python_classes = Test*\n"
        "python_functions = test_*\n"
        "filterwarnings =\n"
        "    ignore::DeprecationWarning\n"
    )
    gitignore_content = (
        "__pycache__/\n"
        "*.py[cod]\n"
        ".pytest_cache/\n"
        ".staging/\n"
        "*.log\n"
        ".env\n"
    )
    readme_content = (
        f"# {project_name}\n\n"
        f"Progetto esterno inizializzato con NK Hub Generation {SCAFFOLDER_VERSION} (Pentad Sovrana 4+1).\n"
        f"Percorso: `{target_dir}`\n"
    )
    ast_test_content = (
        '"""Test automatico di purezza sintattica AST."""\n\n'
        "import ast\n"
        "from pathlib import Path\n\n"
        "def test_ast_syntax_purity():\n"
        "    root_dir = Path(__file__).resolve().parent.parent\n"
        "    src_dir = root_dir / 'src' if (root_dir / 'src').exists() else root_dir\n"
        "    py_files = list(src_dir.rglob('*.py'))\n"
        "    assert len(py_files) > 0, 'Source files must exist'\n"
        "    for py_file in py_files:\n"
        "        code = py_file.read_text(encoding='utf-8')\n"
        "        tree = ast.parse(code, filename=str(py_file))\n"
        "        assert tree is not None, f'Failed parsing {py_file}'\n"
    )
    return {
        ".staging/.gitkeep": "",
        "nk_tracking/quality_baseline.json": build_baseline_json(project_name),
        "requirements.txt": req_content,
        "pytest.ini": pytest_ini_content,
        ".gitignore": gitignore_content,
        "README.md": readme_content,
        "tests/test_ast_purity.py": ast_test_content,
    }


def build_pentad_genome_templates(project_name: str) -> Dict[str, str]:
    """Genera i template della Pentad Sovrana 4+1 per la cartella nk_genome/."""
    return {
        "concept_map.md": f"# Concept Map: {project_name}\n\nVisione architetturale della Pentad Sovrana 4+1.\n",
        "structural_tree.md": f"# Structural Tree: {project_name}\n\nAlbero strutturale DDD del progetto.\n",
        "implementation_plan.md": f"# Implementation Plan: {project_name}\n\nPiano esecutivo atomico.\n",
        "repo_map.md": f"# Repo Map: {project_name}\n\nMappa AST del repository.\n",
        "PATCH_NOTES.md": f"# Patch Notes SSOT: {project_name}\n\nRegistro cronologico delle modifiche verificate.\n",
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


def _resolve_default_external_root(ws_root: Path) -> Path:
    """Risolve la radice predefinita dei progetti esterni preferendo NK Proget/Locale."""
    locale_root, _ = resolve_nk_proget_roots(ws_root)
    if locale_root is not None and locale_root.exists():
        return locale_root
    return ws_root.parent / "NK_External_Projects"


class ExternalProjectScaffolder:
    """Genera la struttura DDD completa e la Pentad Sovrana 4+1 in nk_genome/."""

    def __init__(
        self,
        project_name: str,
        target_dir: Path,
        retrofit: bool = False,
        dry_run: bool = False,
        force: bool = False,
    ) -> None:
        reconfigure_streams()
        self.project_name = project_name.strip()
        self._raw_target = Path(target_dir)
        self._raw_target_str = str(target_dir)
        self.target_dir = self._raw_target.resolve()
        ws_root = Path(_facade_attr("_workspace_root", _workspace_root))
        self.hub_root = ws_root.resolve()
        self.retrofit_mode = bool(retrofit)
        self.dry_run = bool(dry_run)
        self.force = bool(force)
        self._validate_isolation()

    def _assert_not_readonly_online(self, real_target: Path) -> None:
        """Blocca lo scaffolding sul mirror read-only NK Proget/Online."""
        for cand in (self._raw_target, self.target_dir, real_target):
            if is_nk_proget_online_path(cand):
                raise ValueError(
                    f"Violazione [NK_PROGET_ONLINE_READONLY]: il mirror read-only '{self.target_dir}' e protetto da scrittura."
                )

    def _validate_project_name_and_raw_target(self) -> None:
        """Verifica validita del nome progetto, ADS, null-byte e assenza di traversal."""
        bad_tokens = ("..", "/", "\\", ":", "\x00")
        if (
            not self.project_name
            or self.project_name in (".", "..")
            or any(tok in self.project_name for tok in bad_tokens)
            or self.project_name != self.project_name.rstrip(". ")
        ):
            raise ValueError(
                f"Violazione [RULE-PROJECT-ISOLATION]: nome progetto invalido o traversal rilevato: '{self.project_name}'."
            )
        raw_s = self._raw_target_str
        if not raw_s.strip() or "\x00" in raw_s:
            raise ValueError(
                "Violazione [RULE-PROJECT-ISOLATION]: percorso target vuoto o null-byte rilevato."
            )
        tail_after_drive = raw_s[2:] if (len(raw_s) >= 2 and raw_s[1] == ":") else raw_s
        if ":" in tail_after_drive:
            raise ValueError(
                f"Violazione [RULE-PROJECT-ISOLATION]: Alternate Data Stream vietato in '{raw_s}'."
            )
        raw_parts = raw_s.replace("\\", "/").split("/")
        if ".." in self._raw_target.parts or ".." in raw_parts:
            raise ValueError(
                f"Violazione [RULE-PROJECT-ISOLATION]: path traversal '..' vietato in target_dir '{raw_s}'."
            )

    def _validate_target_ancestors(self, skip_sym: Callable[[Path], bool]) -> None:
        """Rifiuta symlink o junction sul target e sui suoi antenati."""
        if skip_sym(self._raw_target):
            raise ValueError(
                f"Violazione [RULE-PROJECT-ISOLATION]: symlink o junction vietato su target_dir '{self._raw_target}'."
            )
        curr_anc = self._raw_target.parent
        while curr_anc != curr_anc.parent:
            if curr_anc.exists() and curr_anc.is_symlink():
                raise ValueError(
                    f"Violazione [RULE-PROJECT-ISOLATION]: symlink antenato vietato '{curr_anc}'."
                )
            if curr_anc.exists() and skip_sym(curr_anc) and len(curr_anc.parts) > 2:
                raise ValueError(
                    f"Violazione [RULE-PROJECT-ISOLATION]: junction antenata vietata '{curr_anc}'."
                )
            curr_anc = curr_anc.parent

    def _validate_not_inside_hub(self) -> None:
        """Impedisce che target_dir o il suo realpath risiedano in NK-Hub o Online."""
        real_target = Path(os.path.realpath(str(self._raw_target)))
        real_hub = Path(os.path.realpath(str(self.hub_root)))
        self._assert_not_readonly_online(real_target)
        for cand_t, cand_h in ((self.target_dir, self.hub_root), (real_target, real_hub)):
            if cand_t == cand_h or cand_h in cand_t.parents:
                raise ValueError(
                    f"Violazione [RULE-PROJECT-ISOLATION]: la cartella target '{self.target_dir}' "
                    f"non puo risiedere dentro NK-Hub ('{self.hub_root}')."
                )

    def _validate_isolation(self) -> None:
        """Rifiuta traversal, symlink, escape e percorsi interni a NK-Hub."""
        self._validate_project_name_and_raw_target()
        skip_sym = _facade_attr("_is_symlink_or_reparse", _is_symlink_or_reparse)
        self._validate_target_ancestors(skip_sym)
        self._validate_not_inside_hub()

    def _assert_safe_child_path(self, child_path: Path) -> None:
        """Garantisce che child_path resti confinato in target_dir senza escape."""
        skip_sym = _facade_attr("_is_symlink_or_reparse", _is_symlink_or_reparse)
        real_base = Path(os.path.realpath(str(self.target_dir)))
        curr = child_path
        while curr != self.target_dir and curr != curr.parent:
            if skip_sym(curr):
                raise ValueError(
                    f"Violazione [RULE-PROJECT-ISOLATION]: symlink o reparse point interno vietato '{curr}'."
                )
            curr = curr.parent
        real_child = Path(os.path.realpath(str(child_path)))
        if real_child != real_base and real_base not in real_child.parents:
            raise ValueError(
                f"Violazione [RULE-PROJECT-ISOLATION]: path escape rilevato '{child_path}' -> '{real_child}'."
            )

    def _create_scaffold_dirs(self, is_dry_run: bool) -> List[str]:
        """Valida e crea le directory DDD del progetto esterno."""
        created_dirs: List[str] = []
        for rel_dir in _SCAFFOLD_DIR_RELS:
            dir_path = self.target_dir / rel_dir
            self._assert_safe_child_path(dir_path)
            if not dir_path.exists() and not is_dry_run:
                dir_path.mkdir(parents=True, exist_ok=True)
            created_dirs.append(str(dir_path))
        return created_dirs

    def _write_scaffold_file(
        self,
        rel_path: str,
        content: str,
        *,
        is_retrofit: bool,
        is_dry_run: bool,
        is_force: bool,
        skip_sym: Callable[[Path], bool],
        created_files: List[str],
        skipped_existing: List[str],
    ) -> None:
        """Scrive in sicurezza un singolo file di progetto rispettando retrofit/force/dry-run."""
        if ".." in Path(rel_path).parts:
            raise ValueError(
                f"Violazione [RULE-PROJECT-ISOLATION]: traversal '..' vietato in '{rel_path}'."
            )
        fpath = self.target_dir / rel_path
        self._assert_safe_child_path(fpath)
        if fpath.exists() and (is_retrofit or not is_force):
            skipped_existing.append(rel_path)
            return
        if not is_dry_run:
            fpath.parent.mkdir(parents=True, exist_ok=True)
            ok, err = atomic_write_text(fpath, content, reparse_check=skip_sym)
            if not ok:
                raise OSError(err or f"Scrittura atomica fallita per {fpath}")
        created_files.append(rel_path)

    def _resolve_pentad_body(
        self, p_name: str, default_body: str, skip_sym: Callable[[Path], bool]
    ) -> str:
        """Recupera eventuale contenuto legacy in genome/ preservando confinamento path."""
        legacy_cand = self.target_dir / "genome" / p_name
        if (
            not skip_sym(self.target_dir / "genome")
            and not skip_sym(legacy_cand)
            and legacy_cand.exists()
            and legacy_cand.is_file()
        ):
            try:
                self._assert_safe_child_path(legacy_cand)
                return legacy_cand.read_text(encoding="utf-8")
            except Exception:
                return default_body
        return default_body

    def retrofit(self, dry_run: Optional[bool] = None) -> Dict[str, Any]:
        """Adegua un progetto esistente creando solo cartelle e file mancanti."""
        return self.scaffold(retrofit=True, dry_run=dry_run, force=False)

    def scaffold(
        self,
        retrofit: Optional[bool] = None,
        dry_run: Optional[bool] = None,
        force: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Crea albero DDD, file di configurazione e Pentad Sovrana 4+1 in nk_genome/."""
        self._validate_isolation()
        is_retrofit = self.retrofit_mode if retrofit is None else bool(retrofit)
        is_dry_run = self.dry_run if dry_run is None else bool(dry_run)
        is_force = self.force if force is None else bool(force)
        if not is_dry_run and not self.target_dir.exists():
            self.target_dir.mkdir(parents=True, exist_ok=True)

        created_dirs = self._create_scaffold_dirs(is_dry_run)
        created_files: List[str] = []
        skipped_existing: List[str] = []
        skip_sym = _facade_attr("_is_symlink_or_reparse", _is_symlink_or_reparse)
        write_kw = {
            "is_retrofit": is_retrofit,
            "is_dry_run": is_dry_run,
            "is_force": is_force,
            "skip_sym": skip_sym,
            "created_files": created_files,
            "skipped_existing": skipped_existing,
        }

        static_map = build_static_project_templates(self.project_name, self.target_dir)
        for rel_p in _STATIC_WRITE_KEYS:
            self._write_scaffold_file(rel_p, static_map[rel_p], **write_kw)
        for p_name, p_body in build_pentad_genome_templates(self.project_name).items():
            eff_body = self._resolve_pentad_body(p_name, p_body, skip_sym)
            self._write_scaffold_file(f"nk_genome/{p_name}", eff_body, **write_kw)
        init_content = build_package_init_content(self.project_name)
        for pkg_rel in PACKAGE_INIT_TARGETS:
            self._write_scaffold_file(pkg_rel, init_content, **write_kw)
        self._write_scaffold_file("tests/test_ast_purity.py", static_map["tests/test_ast_purity.py"], **write_kw)

        return {
            "status": "DRY_RUN" if is_dry_run else "SUCCESS",
            "mode": "retrofit" if is_retrofit else "standard",
            "dry_run": is_dry_run,
            "force": is_force,
            "project_name": self.project_name,
            "target_dir": str(self.target_dir),
            "created_dirs_count": len(created_dirs),
            "created_files_count": len(created_files),
            "created_files": created_files,
            "skipped_existing_count": len(skipped_existing),
            "skipped_existing": skipped_existing,
        }


def _build_cli_parser() -> argparse.ArgumentParser:
    """Costruisce il parser CLI per external_project_scaffolder."""
    parser = argparse.ArgumentParser(
        description="NK Hub Generation 1.0.0-Generation Deterministic External Project Scaffolder"
    )
    parser.add_argument("--name", type=str, required=True, help="Nome del progetto da inizializzare")
    parser.add_argument("--target", type=str, required=False, default=None, help="Percorso assoluto esterno a NK-Hub")
    parser.add_argument("--retrofit", action="store_true", help="Adegua un progetto esistente senza sovrascrivere")
    parser.add_argument("--dry-run", action="store_true", help="Simula le operazioni senza scrivere su disco")
    parser.add_argument("--force", action="store_true", help="Forza la sovrascrittura dei file in modalita standard")
    parser.add_argument("--json", action="store_true", help="Stampa il risultato in formato JSON")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Punto di ingresso CLI per lo scaffolder dei progetti esterni."""
    reconfigure_streams()
    args = _build_cli_parser().parse_args(argv)
    ws_root = Path(_facade_attr("_workspace_root", _workspace_root))
    default_ext_root = _resolve_default_external_root(ws_root)
    target_str = args.target if args.target is not None else str(default_ext_root / args.name)
    try:
        scaffolder = ExternalProjectScaffolder(
            project_name=args.name,
            target_dir=Path(target_str),
            retrofit=bool(args.retrofit),
            dry_run=bool(args.dry_run),
            force=bool(args.force),
        )
        res = scaffolder.scaffold()
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"[NK-SCAFFOLDER] {res['status']} ({res['mode']}): {res['project_name']} -> {res['target_dir']} "
                f"(creati: {res['created_files_count']}, preservati: {res['skipped_existing_count']})"
            )
        return 0
    except ValueError as exc:
        print(f"[ERRORE] {exc}", file=sys.stderr)
        return 1
