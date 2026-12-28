# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib Dual-Track ADR Engine CLI with MADR-Lite entry validation.
"""CLI Dual-Track ADR Engine pure-stdlib (-I -S) con validazione MADR-Lite."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from _internal.adr_engine.chain_and_prompt import (
    _adr_numeric_id,
    _adr_prefix,
    _infer_next_adr_id,
    _is_reparse_or_link,
    _norm_eol,
    _parse_supersedes,
    _read_effective_decisions,
    _safe_rel_posix,
    adr_epoch8,
    build_adr_entry_markdown,
    sanitize_adr_for_prompt,
    verify_decisions_chain,
)
from _internal.adr_engine.invariants import evaluate_adr_invariants

_LANE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MADR_OPTIONS_RE = re.compile(r"\b(?:opzion[ei]|options?)\b", re.IGNORECASE)
_MADR_CONSEQ_RE = re.compile(r"\b(?:conseguenz[ae]|consequences?)\b", re.IGNORECASE)
_MADR_REVISIT_RE = re.compile(r"revisit[- ]if\s*:", re.IGNORECASE)


def _validate_madr_lite_decision(text: str) -> Optional[str]:
    clean = (text or "").strip()
    words = clean.split()
    if len(words) > 250:
        return f"Voce MADR-Lite troppo lunga ({len(words)} > 250 parole)."
    if (
        not _MADR_OPTIONS_RE.search(clean)
        or not _MADR_CONSEQ_RE.search(clean)
        or not _MADR_REVISIT_RE.search(clean)
    ):
        return "Voce MADR-Lite incompleta: richieste >=2 Opzioni, Conseguenze e Revisit-If."
    return None


def _parse_cli_invariants(raw_invs: Sequence[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for raw in raw_invs:
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("--invariant deve essere un oggetto JSON.")
        out.append(obj)
    return out


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="NK Hub Dual-Track ADR Engine CLI")
    for flg in (
        "--verify",
        "--verify-ecosystem",
        "--check-invariants",
        "--epoch",
        "--sanitize",
        "--append",
        "--write",
        "--json",
        "--madr-lite",
        "--strict-invariants",
        "--allow-empty-invariants",
    ):
        p.add_argument(flg, action="store_true")
    for flg, kw in (
        ("--root", {"default": None}),
        ("--lane-id", {"default": None}),
        ("--id", {"dest": "adr_id", "default": None}),
        ("--title", {"default": ""}),
        ("--status", {"default": "ACCEPTED"}),
        ("--decision", {"default": ""}),
        ("--supersedes", {"default": ""}),
        ("--tier", {"default": None}),
        ("--parent-decisions", {"default": None}),
        ("--grandfather-through", {"type": int, "default": 0}),
        ("--grandfather-sha256", {"default": None}),
        ("--invariant", {"action": "append", "default": []}),
    ):
        p.add_argument(flg, **kw)
    return p


def _atomic_write_decisions(target: Path, content: str) -> None:
    if target.exists() and _is_reparse_or_link(target):
        raise ValueError(f"DECISIONS.md reparse/symlink rifiutato: {target}")
    if _is_reparse_or_link(target.parent):
        raise ValueError(f"Directory DECISIONS.md reparse/symlink rifiutata: {target.parent}")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        fd, tmp_str = tempfile.mkstemp(prefix=".decisions_", suffix=".tmp", dir=str(target.parent))
        tmp_path = Path(tmp_str)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_norm_eol(content))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _validate_append_policy(
    args: argparse.Namespace, target_id: str, invs: Sequence[Mapping[str, Any]], dec_body: str
) -> Optional[str]:
    next_num = _adr_numeric_id(target_id)
    is_eco = _adr_prefix(target_id) == "ECO-ADR-"
    status_up = str(args.status or "ACCEPTED").strip().upper()
    allow_empty = bool(getattr(args, "allow_empty_invariants", False))
    strict_new = (is_eco or next_num > 40 or getattr(args, "strict_invariants", False)) and (
        not allow_empty
    )
    if strict_new and status_up == "ACCEPTED" and not invs:
        return (
            "ADR ACCEPTED richiede almeno un invariante AST; usa nk_genome/PATCH_NOTES.md "
            "per log CI."
        )
    need_madr = bool(getattr(args, "madr_lite", False)) or (
        (is_eco or next_num > 40) and status_up == "ACCEPTED"
    )
    return _validate_madr_lite_decision(dec_body) if need_madr else None


def _persist_appended_decisions(
    dec_text: str, section: str, root: Optional[Path], overlay_ctx: Any
) -> Tuple[Optional[str], Optional[str]]:
    if root is None:
        return None, "write_requires_root"
    if _decisions_deleted_in_overlay(overlay_ctx):
        return None, "DECISIONS.md marcato eliminato nell'overlay."
    base_dir = overlay_ctx[1] if overlay_ctx is not None else root
    target_path = Path(base_dir) / "DECISIONS.md"
    updated = (f"{_norm_eol(dec_text).rstrip()}\n\n{section}") if dec_text.strip() else section
    _atomic_write_decisions(target_path, updated)
    return str(target_path), None


def _handle_append_cli(
    args: argparse.Namespace,
    dec_text: str,
    *,
    root: Optional[Path] = None,
    overlay_ctx: Any = None,
) -> Tuple[Dict[str, Any], int]:
    invs = _parse_cli_invariants(args.invariant)
    gf_through = int(getattr(args, "grandfather_through", 0) or 0)
    gf_sha = getattr(args, "grandfather_sha256", None)
    tier_val = getattr(args, "tier", None)
    chain = verify_decisions_chain(
        dec_text, grandfather_through=gf_through, grandfather_sha256=gf_sha
    )
    if not chain["valid"]:
        return {"passed": False, "error": f"Catena ADR esistente invalida: {chain['errors']}"}, 2
    target_id = args.adr_id or _infer_next_adr_id(
        chain, tier=tier_val, grandfather_through=gf_through
    )
    dec_body = args.decision or "Accepted."
    if policy_err := _validate_append_policy(args, target_id, invs, dec_body):
        return {"passed": False, "error": policy_err}, 2
    sec, sha = build_adr_entry_markdown(
        dec_text,
        title=args.title or "Decision",
        decision=dec_body,
        status=args.status,
        supersedes=_parse_supersedes(args.supersedes),
        invariants=invs,
        adr_id=target_id,
        tier=tier_val,
        grandfather_through=gf_through,
        grandfather_sha256=gf_sha,
    )
    payload: Dict[str, Any] = {"passed": True, "event_sha256": sha, "markdown": sec}
    if getattr(args, "write", False):
        written_path, write_err = _persist_appended_decisions(dec_text, sec, root, overlay_ctx)
        if write_err is not None:
            return {"passed": False, "error": write_err}, 2
        payload["written"] = True
        payload["decisions_path"] = written_path
    return payload, 0


def _resolve_ecosystem_index_root(hub_root: Path) -> Path:
    candidates: List[Path] = []
    if len(hub_root.parents) > 1:
        candidates.append(hub_root.parents[1] / "index")
    if hub_root.parents:
        candidates.append(hub_root.parent / "index")
    for cand in candidates:
        if (
            not _is_reparse_or_link(cand)
            and cand.is_dir()
            and not _is_reparse_or_link(cand / "ECOSYSTEM_INDEX.json")
            and (cand / "ECOSYSTEM_INDEX.json").is_file()
            and not _is_reparse_or_link(cand / "DECISIONS.md")
            and (cand / "DECISIONS.md").is_file()
        ):
            return cand.resolve()
    return hub_root


def _resolve_default_root(raw_root: Optional[str], *, verify_ecosystem: bool = False) -> Path:
    if raw_root is not None and str(raw_root).strip():
        return Path(str(raw_root).strip()).resolve()
    here = Path(__file__).resolve()
    hub_root = here.parents[3] if len(here.parents) > 3 else here.parent
    for anc in here.parents:
        if anc.name == ".staging":
            hub_root = anc.parent
            break
        if anc.name == "scripts" and anc.parent.name != ".staging":
            if anc.parent.parent.name == "lanes" and anc.parent.parent.parent.name == ".staging":
                hub_root = anc.parent.parent.parent.parent
            else:
                hub_root = anc.parent
            break
    if verify_ecosystem:
        return _resolve_ecosystem_index_root(hub_root)
    return hub_root


def _decisions_deleted_in_overlay(overlay_ctx: Any) -> bool:
    if not overlay_ctx or len(overlay_ctx) < 3:
        return False
    return any(
        str(x).replace("\\", "/").lstrip("./").lower() == "decisions.md" for x in overlay_ctx[2]
    )


def _attach_local_chain_result(
    args: argparse.Namespace, dec_text: str, result: Dict[str, Any]
) -> None:
    local_chain = verify_decisions_chain(
        dec_text,
        grandfather_through=int(getattr(args, "grandfather_through", 0) or 0),
        grandfather_sha256=getattr(args, "grandfather_sha256", None),
    )
    result["local_chain_valid"] = local_chain["valid"]
    result["local_count"] = local_chain["count"]
    if not local_chain["valid"]:
        result["passed"] = False
        result["errors"].extend(f"local:{err}" for err in local_chain["errors"])


def _verify_ecosystem_cli(
    args: argparse.Namespace, root: Path, dec_text: Optional[str]
) -> Tuple[Dict[str, Any], int]:
    parent_raw = getattr(args, "parent_decisions", None)
    eco_path = Path(parent_raw).resolve() if parent_raw else (root / "DECISIONS.md")
    if _is_reparse_or_link(eco_path) or not eco_path.is_file():
        return {
            "passed": False,
            "chain_valid": False,
            "count": 0,
            "epoch8": "",
            "errors": [f"ecosystem_decisions_missing_or_reparse: {eco_path}"],
            "violations": [],
        }, 2
    eco_chain = verify_decisions_chain(eco_path.read_text(encoding="utf-8-sig", errors="replace"))
    errs = list(eco_chain["errors"])
    if eco_chain["count"] == 0:
        errs.append("ecosystem_decisions_empty")
    eco_prefix_ok = {_adr_prefix(e["adr_id"]) for e in eco_chain["entries"]} == {"ECO-ADR-"}
    if eco_chain["entries"] and not eco_prefix_ok:
        errs.append("ecosystem_chain_requires_eco_adr_prefix")
    result: Dict[str, Any] = {
        "passed": len(errs) == 0,
        "chain_valid": bool(eco_chain["valid"]) and eco_prefix_ok,
        "count": eco_chain["count"],
        "epoch8": eco_chain["epoch8"],
        "parent_decisions": str(eco_path),
        "errors": errs,
        "violations": [],
    }
    if parent_raw and dec_text is not None and eco_path != (root / "DECISIONS.md").resolve():
        _attach_local_chain_result(args, dec_text, result)
    return result, (0 if result["passed"] else 2)


def _verify_local_decisions_cli(
    args: argparse.Namespace, root: Path, overlay_ctx: Any, dec_text: Optional[str]
) -> Tuple[Dict[str, Any], int]:
    if dec_text is None or _decisions_deleted_in_overlay(overlay_ctx):
        return {
            "passed": False,
            "chain_valid": False,
            "count": 0,
            "epoch8": "",
            "errors": ["DECISIONS.md mancante o marcato eliminato."],
            "violations": [],
        }, 2
    chain = verify_decisions_chain(
        dec_text,
        grandfather_through=int(getattr(args, "grandfather_through", 0) or 0),
        grandfather_sha256=getattr(args, "grandfather_sha256", None),
    )
    if chain["count"] == 0:
        errs = list(chain["errors"]) or ["DECISIONS.md vuoto (nessun ADR nella catena)."]
        return {
            "passed": False,
            "chain_valid": False,
            "count": 0,
            "epoch8": chain["epoch8"],
            "errors": errs,
            "violations": [],
        }, 2
    req_after = 0 if getattr(args, "strict_invariants", False) else 40
    viols = (
        evaluate_adr_invariants(
            root, overlay_ctx=overlay_ctx, require_invariants_after_id=req_after
        )
        if args.check_invariants
        else []
    )
    passed = bool(chain["valid"]) and (len(viols) == 0)
    return {
        "passed": passed,
        "chain_valid": chain["valid"],
        "count": chain["count"],
        "epoch8": chain["epoch8"],
        "errors": chain["errors"],
        "violations": viols,
    }, (0 if passed else 2)


def _dispatch_cli(
    args: argparse.Namespace, root: Path, overlay_ctx: Any
) -> Tuple[Dict[str, Any], int]:
    dec_text, _ = _read_effective_decisions(root, overlay_ctx=overlay_ctx)
    if args.epoch:
        res_ep = adr_epoch8(root, decisions_text=dec_text or "")
        return {"passed": True, "epoch8": res_ep, "has_decisions": dec_text is not None}, 0
    if args.sanitize:
        return {"passed": True, "sanitized": sanitize_adr_for_prompt(dec_text or "")}, 0
    if args.append:
        return _handle_append_cli(args, dec_text or "", root=root, overlay_ctx=overlay_ctx)
    if getattr(args, "verify_ecosystem", False):
        return _verify_ecosystem_cli(args, root, dec_text)
    return _verify_local_decisions_cli(args, root, overlay_ctx, dec_text)


def _validate_adr_lane_id(raw_lane: str) -> str:
    clean = str(raw_lane or "").strip()
    if (
        not clean
        or ".." in clean
        or "/" in clean
        or "\\" in clean
        or ":" in clean
        or not _LANE_ID_RE.fullmatch(clean)
    ):
        raise ValueError(f"lane_id non valido: {raw_lane!r}")
    return clean


def _load_lane_deleted(lane_dir: Path) -> Tuple[str, ...]:
    tomb = lane_dir / ".deleted_files.json"
    if not tomb.exists():
        return ()
    if _is_reparse_or_link(tomb) or not tomb.is_file():
        raise ValueError(f"Manifest .deleted_files.json non valido: {tomb}")
    raw = json.loads(tomb.read_text(encoding="utf-8-sig"))
    items = (
        raw
        if isinstance(raw, list)
        else (
            raw.get("deleted_files")
            if isinstance(raw, dict) and isinstance(raw.get("deleted_files"), list)
            else None
        )
    )
    if items is None or not all(isinstance(x, str) for x in items):
        raise ValueError("Formato .deleted_files.json non valido")
    return tuple(n for x in items if (n := _safe_rel_posix(x)))


def _run_cli_main(args: Any) -> Tuple[Dict[str, Any], int]:
    """Valida root/lane_id ed esegue il dispatch CLI ADR catturando errori di I/O o schema."""
    want_eco_default = bool(getattr(args, "verify_ecosystem", False)) and not getattr(
        args, "parent_decisions", None
    )
    root = _resolve_default_root(args.root, verify_ecosystem=want_eco_default)
    if not root.exists() or not root.is_dir():
        return {"passed": False, "error": f"root_not_directory: {root}"}, 2
    try:
        overlay_ctx = None
        if args.lane_id is not None:
            lane_dir = root / ".staging" / "lanes" / _validate_adr_lane_id(args.lane_id)
            overlay_ctx = (root, lane_dir, _load_lane_deleted(lane_dir))
        return _dispatch_cli(args, root, overlay_ctx)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        return {"passed": False, "error": str(exc)}, 2


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entrypoint CLI pure-stdlib per Dual-Track ADR Engine."""
    args = _build_parser().parse_args(argv)
    payload, rc = _run_cli_main(args)
    print(json.dumps(payload, indent=(2 if args.json else None), ensure_ascii=False))
    return rc


__all__ = [
    "main",
]
