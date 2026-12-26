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

from .security_templates import _VALID_ISOLATIONS, build_idor_scaffold_files  # noqa: F401
from .templates import (  # noqa: F401
    PACKAGE_INIT_TARGETS,
    SCAFFOLDER_VERSION,
    VALID_TEMPLATES,
    build_baseline_json,
    build_nk_project_json,
    build_package_init_content,
    build_pentad_genome_templates,
    build_static_project_templates,
    build_template_spec,
)

__all__ = (
    "ExternalProjectScaffolder",
    "PACKAGE_INIT_TARGETS",
    "SCAFFOLDER_VERSION",
    "VALID_TEMPLATES",
    "_FACADE_MOD_NAMES",
    "_INTERNAL_PKG_DIR",
    "_build_cli_parser",
    "_facade_attr",
    "_is_symlink_or_reparse",
    "_resolve_default_external_root",
    "_scripts_dir",
    "_workspace_root",
    "build_baseline_json",
    "build_idor_scaffold_files",
    "build_nk_project_json",
    "build_package_init_content",
    "build_pentad_genome_templates",
    "build_static_project_templates",
    "build_template_spec",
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


def _facade_attr(attr_name: str, default: Any) -> Any:
    """Delega la risoluzione facciata a nk_common.resolve_facade_attr."""
    return resolve_facade_attr(_FACADE_MOD_NAMES, attr_name, default)


def _is_symlink_or_reparse(path_obj: Path) -> bool:
    """Rileva symlink o reparse point Win32 delegando a nk_common.io.is_reparse_entry."""
    return is_reparse_entry(path_obj)


def _resolve_default_external_root(ws_root: Path) -> Path:
    """Risolve la radice predefinita dei progetti esterni preferendo NK Proget/Locale."""
    locale_root, _ = resolve_nk_proget_roots(ws_root)
    if locale_root is not None and locale_root.exists():
        return locale_root
    return ws_root.parent / "NK_External_Projects"


def _normalize_ux_mode(ux_mode: Optional[str]) -> str:
    eff_ux = str(ux_mode or "vibe").strip().lower() or "vibe"
    if eff_ux not in ("vibe", "pro"):
        raise ValueError(f"ux_mode non valido: '{eff_ux}'. Attesi: ('vibe', 'pro')")
    return eff_ux


def _normalize_data_isolation(data_isolation: Optional[str]) -> str:
    eff_iso = str(data_isolation or "multi_user_rbac").strip() or "multi_user_rbac"
    if eff_iso not in _VALID_ISOLATIONS:
        raise ValueError(f"data_isolation non valida: '{eff_iso}'. Attese: {_VALID_ISOLATIONS}")
    return eff_iso


def _merge_code_shape_payload(existing_text: str, generated_text: str) -> Optional[str]:
    """Unisce code_shape dal JSON generato in un nk_project.json esistente se assente."""
    try:
        existing = json.loads(existing_text)
        generated = json.loads(generated_text)
    except ValueError:
        return None
    cs_block = generated.get("code_shape") if isinstance(generated, dict) else None
    if (
        not isinstance(existing, dict)
        or isinstance(existing.get("code_shape"), dict)
        or not isinstance(cs_block, dict)
    ):
        return None
    return json.dumps({**existing, "code_shape": cs_block}, indent=2, ensure_ascii=False) + "\n"


class ExternalProjectScaffolder:
    """Genera la struttura DDD completa e la Pentad Sovrana 4+1 in nk_genome/."""

    def __init__(
        self,
        project_name: str,
        target_dir: Path,
        retrofit: bool = False,
        dry_run: bool = False,
        force: bool = False,
        template: str = "python",
        data_isolation: Optional[str] = None,
        with_idor_guard: bool = False,
        ux_mode: Optional[str] = None,
        intake_spec: Optional[Dict[str, Any]] = None,
    ) -> None:
        reconfigure_streams()
        if template not in VALID_TEMPLATES:
            raise ValueError(f"Template non valido: '{template}'. Attesi: {VALID_TEMPLATES}")
        self.project_name = project_name.strip()
        self.template = str(template)
        self.data_isolation = _normalize_data_isolation(data_isolation)
        self.with_idor_guard = bool(with_idor_guard)
        self.ux_mode = _normalize_ux_mode(ux_mode)
        self.intake_spec = intake_spec if isinstance(intake_spec, dict) else None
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
                    "Violazione [NK_PROGET_ONLINE_READONLY]: il mirror read-only "
                    f"'{self.target_dir}' e protetto da scrittura."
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
                "Violazione [RULE-PROJECT-ISOLATION]: nome progetto invalido o traversal "
                f"rilevato: '{self.project_name}'."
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
                "Violazione [RULE-PROJECT-ISOLATION]: path traversal '..' vietato in "
                f"target_dir '{raw_s}'."
            )

    def _validate_target_ancestors(self, skip_sym: Callable[[Path], bool]) -> None:
        """Rifiuta symlink o junction sul target e sui suoi antenati (inclusi percorsi relativi)."""
        abs_target = Path(os.path.abspath(str(self._raw_target)))
        for cand in (self._raw_target, abs_target):
            if skip_sym(cand):
                raise ValueError(
                    "Violazione [RULE-PROJECT-ISOLATION]: symlink o junction vietato su "
                    f"target_dir '{self._raw_target}'."
                )
        curr_anc = abs_target.parent
        while curr_anc != curr_anc.parent:
            if curr_anc.exists() and (curr_anc.is_symlink() or skip_sym(curr_anc)):
                raise ValueError(
                    "Violazione [RULE-PROJECT-ISOLATION]: symlink o junction antenata "
                    f"vietata '{curr_anc}'."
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
        curr = Path(os.path.abspath(str(child_path)))
        while curr != self.target_dir and curr != curr.parent:
            if skip_sym(curr):
                raise ValueError(
                    "Violazione [RULE-PROJECT-ISOLATION]: symlink o reparse point interno "
                    f"vietato '{curr}'."
                )
            curr = curr.parent
        real_child = Path(os.path.realpath(str(child_path)))
        if real_child != real_base and real_base not in real_child.parents:
            raise ValueError(
                "Violazione [RULE-PROJECT-ISOLATION]: path escape rilevato "
                f"'{child_path}' -> '{real_child}'."
            )

    def _create_scaffold_dirs(self, dir_rels: Sequence[str], is_dry_run: bool) -> List[str]:
        """Valida e crea le directory DDD del progetto esterno."""
        created_dirs: List[str] = []
        for rel_dir in dir_rels:
            dir_path = self.target_dir / rel_dir
            self._assert_safe_child_path(dir_path)
            if not dir_path.exists() and not is_dry_run:
                dir_path.mkdir(parents=True, exist_ok=True)
            created_dirs.append(str(dir_path))
        return created_dirs

    def _maybe_merge_nk_project_code_shape(
        self,
        rel_path: str,
        fpath: Path,
        content: str,
        is_retrofit: bool,
        is_dry_run: bool,
        skip_sym: Callable[[Path], bool],
    ) -> bool:
        """Unisce non-distruttivamente code_shape in nk_project.json esistente durante retrofit."""
        if (
            not is_retrofit
            or rel_path != "nk_project.json"
            or skip_sym(fpath)
            or not fpath.is_file()
        ):
            return False
        try:
            existing_text = fpath.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            return False
        merged_text = _merge_code_shape_payload(existing_text, content)
        if merged_text is None:
            return False
        if not is_dry_run:
            ok, err = atomic_write_text(
                fpath, merged_text, reparse_check=skip_sym, fsync_data=False
            )
            if not ok:
                raise OSError(err or f"Scrittura atomica fallita per {fpath}")
        return True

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
            if self._maybe_merge_nk_project_code_shape(
                rel_path, fpath, content, is_retrofit, is_dry_run, skip_sym
            ):
                created_files.append(rel_path)
                return
            skipped_existing.append(rel_path)
            return
        if not is_dry_run:
            fpath.parent.mkdir(parents=True, exist_ok=True)
            ok, err = atomic_write_text(fpath, content, reparse_check=skip_sym, fsync_data=False)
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

    def _maybe_write_idor_files(self, write_kw: Dict[str, Any]) -> None:
        if not self.with_idor_guard:
            return
        for rel_p, body in build_idor_scaffold_files(self.template, self.data_isolation).items():
            self._write_scaffold_file(rel_p, body, **write_kw)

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
        _normalize_data_isolation(self.data_isolation)
        self._validate_isolation()
        is_retrofit = self.retrofit_mode if retrofit is None else bool(retrofit)
        is_dry_run = self.dry_run if dry_run is None else bool(dry_run)
        is_force = self.force if force is None else bool(force)
        if not is_dry_run and not self.target_dir.exists():
            self.target_dir.mkdir(parents=True, exist_ok=True)

        dir_rels, static_map, init_targets = build_template_spec(
            self.project_name,
            self.target_dir,
            template=self.template,
            data_isolation=self.data_isolation,
            ux_mode=self.ux_mode,
            intake_spec=self.intake_spec,
            hub_root=self.hub_root,
        )
        created_dirs = self._create_scaffold_dirs(dir_rels, is_dry_run)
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

        for rel_p, body in static_map.items():
            self._write_scaffold_file(rel_p, body, **write_kw)
        for p_name, p_body in build_pentad_genome_templates(self.project_name).items():
            eff_body = self._resolve_pentad_body(p_name, p_body, skip_sym)
            self._write_scaffold_file(f"nk_genome/{p_name}", eff_body, **write_kw)
        init_content = build_package_init_content(self.project_name)
        for pkg_rel in init_targets:
            self._write_scaffold_file(pkg_rel, init_content, **write_kw)
        self._maybe_write_idor_files(write_kw)

        return {
            "status": "DRY_RUN" if is_dry_run else "SUCCESS",
            "mode": "retrofit" if is_retrofit else "standard",
            "template": self.template,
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
    parser.add_argument(
        "--name", type=str, required=True, help="Nome del progetto da inizializzare"
    )
    parser.add_argument(
        "--target",
        type=str,
        required=False,
        default=None,
        help="Percorso assoluto esterno a NK-Hub",
    )
    parser.add_argument(
        "--template",
        type=str,
        choices=VALID_TEMPLATES,
        default="python",
        help="Template progetto (python, node-ts, fullstack)",
    )
    parser.add_argument(
        "--retrofit", action="store_true", help="Adegua un progetto esistente senza sovrascrivere"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Simula le operazioni senza scrivere su disco"
    )
    parser.add_argument(
        "--force", action="store_true", help="Forza la sovrascrittura dei file in modalita standard"
    )
    parser.add_argument(
        "--with-idor-guard", action="store_true", help="Include guard e test IDOR opt-in"
    )
    parser.add_argument(
        "--data-isolation",
        type=str,
        default=None,
        help="Profilo isolamento dati (multi_user_rbac, multi_tenant, single_user_local)",
    )
    parser.add_argument(
        "--ux-mode",
        choices=("vibe", "pro"),
        default="vibe",
        help="Profilo UX predefinito per nk_project.json",
    )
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
            template=str(args.template),
            data_isolation=getattr(args, "data_isolation", None),
            with_idor_guard=bool(getattr(args, "with_idor_guard", False)),
            ux_mode=getattr(args, "ux_mode", None),
        )
        res = scaffolder.scaffold()
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(
                f"[NK-SCAFFOLDER] {res['status']} ({res['mode']}): "
                f"{res['project_name']} -> {res['target_dir']} "
                f"(creati: {res['created_files_count']}, "
                f"preservati: {res['skipped_existing_count']})"
            )
        return 0
    except ValueError as exc:
        print(f"[ERRORE] {exc}", file=sys.stderr)
        return 1
