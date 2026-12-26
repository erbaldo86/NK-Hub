# [ROLE]: SBFL pytest bridge mirror, command rewriting, and CLI rendering helpers.
"""Helper NVMe mirror, riscrittura comandi pytest e formattazione output CLI per SBFL."""

from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from _internal.sbfl_pytest_bridge import (
    CoverageRecord,
    PytestRunSummary,
    _ensure_staging_pkg,
    build_hybrid_fl_slices,
    split_stmt,
)

_ensure_staging_pkg(Path(__file__).resolve().parent)

from _internal.nk_common.isolated_test_runner import mirror_workspace_to_nvme  # noqa: E402
from _internal.nk_common.paths import resolve_staging_dir, validate_lane_id  # noqa: E402
from _internal.sbfl_pytest_bridge.matrix_engine import (  # noqa: E402
    CoverageMatrix,
    SBFLEngine,
    _classify_pytest_line,
    _format_hint_filename,
    _run_plugin_pass_cov,
)

_PYTEST_CMD_RE = re.compile(
    r"(?:^|\s)(?:[\"']?[^\s\"']*[/\\])?pytest(?:\.exe)?(?=$|\s)|(?:^|\s)-m\s+pytest(?=$|\s)",
    re.IGNORECASE,
)
_QUIET_FLAG_RE = re.compile(r"^-q+$|^--quiet$")
_VERBOSE_FLAG_RE = re.compile(r"^-v+$|^--verbose$")


def _collect_passed_lines_trace_fallback(
    passed_test_names: Sequence[str],
    exec_root: Path,
    self_cwd: Path,
    run_fn: Any,
    norm_hint: Optional[str],
    timeout_sec: float,
) -> Dict[Tuple[str, int], int]:
    """Fallback pulito via temp pytest plugin sys.settrace/sys.monitoring senza trace CLI."""
    _ = self_cwd
    selected = [t for t in passed_test_names if t and t.strip()]
    if not selected:
        return {}
    return (
        _run_plugin_pass_cov(
            selected,
            exec_root,
            run_fn,
            _format_hint_filename(norm_hint),
            timeout_sec,
            prefer_settrace=True,
        )
        or {}
    )


def _is_pytest_command(cmd_str: str) -> bool:
    return bool(_PYTEST_CMD_RE.search(cmd_str or ""))


def _split_tokens_keep_quotes(cmd_str: str) -> List[str]:
    tokens, buf, quote = [], [], None
    for ch in cmd_str:
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            buf.append(ch)
        elif ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf.clear()
        else:
            buf.append(ch)
    if buf:
        tokens.append("".join(buf))
    return tokens


def _strip_quiet_and_add_verbose(cmd: Sequence[str] | str) -> Sequence[str] | str:
    if isinstance(cmd, str):
        tokens = [
            tok for tok in _split_tokens_keep_quotes(cmd) if not _QUIET_FLAG_RE.fullmatch(tok)
        ]
        if not any(_VERBOSE_FLAG_RE.fullmatch(tok) for tok in tokens):
            tokens.append("-v")
        return " ".join(tokens)
    tokens_seq = [str(part) for part in cmd if not _QUIET_FLAG_RE.fullmatch(str(part))]
    if not any(_VERBOSE_FLAG_RE.fullmatch(tok) for tok in tokens_seq):
        tokens_seq.append("-v")
    return tokens_seq


def _append_pytest_iso_flags(cmd: Sequence[str] | str, basetemp_dir: Path) -> Sequence[str] | str:
    bt_flag = f"--basetemp={basetemp_dir.as_posix()}"
    if isinstance(cmd, str):
        parts = [cmd]
        if "no:cacheprovider" not in cmd:
            parts.append("-p no:cacheprovider")
        if "--basetemp" not in cmd:
            parts.append(bt_flag)
        return " ".join(parts)
    out = [str(part) for part in cmd]
    joined = " ".join(out)
    if "no:cacheprovider" not in joined:
        out.extend(["-p", "no:cacheprovider"])
    if "--basetemp" not in joined:
        out.append(bt_flag)
    return out


def _replace_path_variants(text: str, variants: Sequence[str], replacement: str) -> str:
    """Sostituisce varianti di percorso gestendo match case-insensitive su Windows via normcase."""
    if not text:
        return text
    ci = os.path.normcase("A") != "A"
    out, norm_out = text, (os.path.normcase(text) if ci else text)
    for v in variants:
        if not v:
            continue
        if ci and os.path.normcase(v) in norm_out:
            out = re.sub(re.escape(v), lambda _m, rep=replacement: rep, out, flags=re.IGNORECASE)
            norm_out = os.path.normcase(out)
        elif not ci and v in out:
            out = out.replace(v, replacement)
    return out


def _rewrite_cmd_for_mirror(
    cmd: Sequence[str] | str, src_root: Path, mirror_dir: Path
) -> Sequence[str] | str:
    variants = tuple(
        dict.fromkeys((str(src_root), src_root.as_posix(), str(src_root).replace("/", "\\")))
    )
    mirror_posix = mirror_dir.as_posix()
    return (
        _replace_path_variants(cmd, variants, mirror_posix)
        if isinstance(cmd, str)
        else [_replace_path_variants(str(part), variants, mirror_posix) for part in cmd]
    )


def _normalize_mirror_output(text: str, mirror_dir: Path) -> str:
    if not text:
        return text
    return _replace_path_variants(
        text,
        (
            f"{mirror_dir.as_posix()}/",
            f"{str(mirror_dir)}\\",
            mirror_dir.as_posix(),
            str(mirror_dir),
        ),
        "",
    )


def _is_sbfl_facade_mod(mod: Any, direct_ids: Set[int]) -> bool:
    if id(mod) in direct_ids:
        return True
    mod_file = getattr(mod, "__file__", "") or ""
    return mod_file.endswith(("rsi_convergence_engine.py", "rsi_convergence_engine.pyc"))


def _resolve_bridge_facade_attr(attr_name: str, default_val: Any) -> Any:
    facade_names = ("rsi_convergence_engine", "scripts.rsi_convergence_engine")
    direct = [sys.modules[n] for n in facade_names if sys.modules.get(n) is not None]
    direct_ids = {id(m) for m in direct}
    for mod in (*direct, *reversed(list(sys.modules.values()))):
        if mod is None or not _is_sbfl_facade_mod(mod, direct_ids):
            continue
        try:
            mod_vars = vars(mod)
        except TypeError:
            continue
        if (
            attr_name in mod_vars
            and (val := getattr(mod, attr_name)) is not None
            and val is not default_val
        ):
            return val
    return default_val


def _resolve_nvme_staging_arg(
    ws_root: Path, stage_dir: Optional[Path], lane_id: Optional[str]
) -> Tuple[Optional[Path], bool]:
    if lane_id is not None or stage_dir is not None:
        eff_stg, _ = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir)
        return eff_stg, bool(eff_stg.is_dir())
    return None, (ws_root / ".staging").is_dir()


def _init_sbfl_scope(
    stage_dir: Optional[Path], lane_id: Optional[str]
) -> Tuple[Optional[str], Optional[Path]]:
    norm_lane = (
        validate_lane_id(lane_id) if (lane_id is not None and str(lane_id).strip()) else None
    )
    return norm_lane, (Path(stage_dir).resolve() if stage_dir is not None else None)


def _create_nvme_mirror(
    ws_root: Path, *, stage_dir: Optional[Path] = None, lane_id: Optional[str] = None
) -> Tuple[Path, Path]:
    """Crea un mirror NVMe temporaneo in TEMP (rispettando lane_id/stage_dir senza siblings)."""
    eff_stg, apply_ov = _resolve_nvme_staging_arg(ws_root, stage_dir, lane_id)
    mirror_dir = mirror_workspace_to_nvme(
        ws_root,
        staging_dir=eff_stg,
        prefix="nk_sbfl_iso_",
        apply_overlay=apply_ov,
        mirror_siblings=False,
        lane_id=lane_id,
    )
    if ws_root.is_dir():
        for entry in ws_root.iterdir():
            if (
                entry.is_file()
                and entry.suffix.lower() == ".py"
                and not (mirror_dir / entry.name).exists()
            ):
                shutil.copy2(entry, mirror_dir / entry.name)
    basetemp = mirror_dir.parent / "basetemp"
    basetemp.mkdir(parents=True, exist_ok=True)
    return mirror_dir, basetemp


def _count_retained_errors(
    last_summary: PytestRunSummary, flaky_set: Set[str], ret_fail: Sequence[str]
) -> int:
    passed_tmp, failed_tmp, err_tests = [], [], []
    for line in last_summary.raw_stdout.splitlines():
        _classify_pytest_line(line.strip(), passed_tmp, failed_tmp, error_tests=err_tests)
    if err_tests:
        return max(0, last_summary.error_count - sum(1 for t in err_tests if t in flaky_set))
    return 0 if (not ret_fail and flaky_set) else last_summary.error_count


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="NK Hub Generation 1.0.0-Generation SSOT Pytest-SBFL Ochiai Bridge & Engine"
    )
    for fl, kw in (
        (
            "--test-cmd",
            {"type": str, "default": None, "help": "Comando pytest da eseguire in modalita bridge"},
        ),
        (
            "--target-file",
            {"type": str, "default": None, "help": "File sorgente target da localizzare"},
        ),
        ("--cwd", {"type": str, "default": None, "help": "Directory di lavoro"}),
        ("--stage-dir", {"type": str, "default": None, "help": "Cartella staging opzionale"}),
        (
            "--lane-id",
            {"type": str, "default": None, "help": "ID lane isolata in .staging/lanes/<id>/"},
        ),
        (
            "--collect-pass-coverage",
            {
                "action": argparse.BooleanOptionalAction,
                "default": True,
                "help": "Raccoglie copertura pass/fail per calibrare spettro",
            },
        ),
        (
            "--records-file",
            {
                "type": str,
                "default": None,
                "help": "File JSON contenente una lista di CoverageRecord",
            },
        ),
        (
            "--hybrid-fl",
            {"action": "store_true", "help": "Emette al massimo 3 slice AST/sorgente compatte"},
        ),
        (
            "--tri-pass",
            {"action": "store_true", "help": "Esegue Tri-Pass Voting M-11 per filtrare test flaky"},
        ),
        ("--json", {"action": "store_true", "help": "Stampa il payload JSON compatto"}),
    ):
        parser.add_argument(fl, **kw)
    return parser


def _compute_matrix_payload(records_file: Optional[str]) -> Tuple[Any, List[Any]]:
    if records_file:
        records = [
            CoverageRecord.model_validate(item)
            for item in json.loads(Path(records_file).read_text(encoding="utf-8-sig"))
        ]
    else:
        records = [
            CoverageRecord(test_id="T1", passed=False, executed_statements=["module.py:10"]),
            CoverageRecord(test_id="T2", passed=True, executed_statements=["module.py:20"]),
        ]
    engine = SBFLEngine()
    ranked = engine.analyze(CoverageMatrix.from_records(records))
    return engine.generate_diagnostic_payload(ranked), ranked


def _run_matrix_cli(records_file: Optional[str]) -> int:
    payload, _ = _compute_matrix_payload(records_file)
    print(payload.to_compact_json())
    return 0


def _emit_hybrid_matrix_cli(records_file: Optional[str], cwd: Optional[str]) -> int:
    payload, ranked = _compute_matrix_payload(records_file)
    slices = build_hybrid_fl_slices(
        [(*split_stmt(item.statement), float(item.ochiai)) for item in ranked[:3]],
        [Path(cwd).resolve() if cwd else Path.cwd()],
        max_blocks=3,
        max_tokens=80,
    )
    out = json.loads(payload.to_compact_json())
    out["hybrid_slices"] = slices
    print(json.dumps(out, separators=(",", ":"), ensure_ascii=False))
    return 0


def _emit_bridge_result(summary: Any, loc: Any, as_json: bool) -> int:
    if as_json:
        print(
            loc.render_payload_json()
            if loc
            else json.dumps(
                {"status": "PASSED", "total_tests": summary.total_tests},
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )
    elif loc:
        tar, dst = float(getattr(loc, "tarantula", 0.0)), float(getattr(loc, "dstar", 0.0))
        ef, ep = int(getattr(loc, "n_ef", 0)), int(getattr(loc, "n_ep", 0))
        nf, np_cnt = int(getattr(loc, "n_nf", 0)), int(getattr(loc, "n_np", 0))
        print(
            f"🔴 [SBFL-OCHIAI] Fault detected at {loc.file_path}:{loc.line_number} "
            f"(Score: {loc.suspiciousness})"
        )
        print(
            f"   SBFL: Ochiai={loc.suspiciousness:.4f} Tarantula={tar:.4f} "
            f"DStar={dst:.4f} Spectrum=(ef={ef}, ep={ep}, nf={nf}, np={np_cnt})"
        )
        print(f"   Error: {loc.error_type}: {loc.error_message}")
        if loc.failing_line_content:
            print(f"   Code:  {loc.failing_line_content}")
        print(f"   Compact Payload: {loc.render_payload_json()}")
    else:
        print(f"🟢 [SBFL-OCHIAI] All {summary.total_tests} tests PASSED.")
    return int(summary.exit_code)


def _resolve_hybrid_slices_from_bridge(bridge: Any, loc: Any) -> List[Dict[str, Any]]:
    if cached := getattr(bridge, "last_hybrid_slices", None):
        return list(cached)
    ranked = getattr(bridge, "last_ranked_scores", []) or []
    cands: List[Tuple[str, int, float]] = [
        (*split_stmt(item.statement), float(item.ochiai)) for item in ranked[:3]
    ]
    if not cands and loc is not None:
        cands = [(str(loc.file_path), int(loc.line_number), float(loc.suspiciousness))]
    return build_hybrid_fl_slices(
        cands,
        [getattr(bridge, "_active_mirror_dir", None), getattr(bridge, "cwd", Path.cwd())],
        max_blocks=3,
        max_tokens=80,
    )


def _emit_hybrid_bridge_result(summary: Any, loc: Any, bridge: Any, as_json: bool) -> int:
    slices = _resolve_hybrid_slices_from_bridge(bridge, loc)
    if as_json:
        base_obj = (
            json.loads(loc.render_payload_json())
            if loc
            else {"status": "PASSED", "total_tests": summary.total_tests}
        )
        base_obj["hybrid_slices"] = slices
        print(json.dumps(base_obj, separators=(",", ":"), ensure_ascii=False))
        return int(summary.exit_code)
    rc = _emit_bridge_result(summary, loc, False)
    for idx, sl in enumerate(slices, start=1):
        print(f"   [HYBRID-FL #{idx} {sl['loc']} | {sl['tokens']} tok]\n{sl['slice']}")
    return rc


def _instantiate_sbfl_bridge(bridge_cls: Any, args: Any) -> Any:
    kw: dict[str, Any] = {"cwd": Path(args.cwd) if args.cwd else None}
    try:
        params = inspect.signature(bridge_cls).parameters
        has_var = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        for k, v in (
            ("lane_id", getattr(args, "lane_id", None)),
            ("stage_dir", Path(args.stage_dir) if getattr(args, "stage_dir", None) else None),
        ):
            if v is not None and (has_var or k in params):
                kw[k] = v
    except (TypeError, ValueError):
        pass
    return bridge_cls(**kw)


__all__ = [
    "_PYTEST_CMD_RE",
    "_QUIET_FLAG_RE",
    "_VERBOSE_FLAG_RE",
    "_append_pytest_iso_flags",
    "_build_cli_parser",
    "_collect_passed_lines_trace_fallback",
    "_compute_matrix_payload",
    "_count_retained_errors",
    "_create_nvme_mirror",
    "_emit_bridge_result",
    "_emit_hybrid_bridge_result",
    "_emit_hybrid_matrix_cli",
    "_init_sbfl_scope",
    "_instantiate_sbfl_bridge",
    "_is_pytest_command",
    "_is_sbfl_facade_mod",
    "_normalize_mirror_output",
    "_replace_path_variants",
    "_resolve_bridge_facade_attr",
    "_resolve_hybrid_slices_from_bridge",
    "_resolve_nvme_staging_arg",
    "_rewrite_cmd_for_mirror",
    "_run_matrix_cli",
    "_split_tokens_keep_quotes",
    "_strip_quiet_and_add_verbose",
]
