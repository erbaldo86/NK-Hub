#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Sovereign domain-agnostic worker-fence/v1 CLI for EX-06 HMAC worker containment.
"""
Sovereign domain-agnostic worker-fence/v1 CLI for NK Hub.
Modulo: scripts/nk_worker_fence.py.
@domain_id: DOM-01
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

__nk_domain__: str = "DOM-01"
__nk_role__: str = "worker_fence"

_SD = os.path.dirname(os.path.realpath(__file__))
_PD = os.path.dirname(_SD)
_GD = os.path.dirname(_PD)
_PROD_SD = (
    os.path.join(_GD, "scripts")
    if os.path.basename(_PD) == ".staging"
    else (
        os.path.join(os.path.dirname(os.path.dirname(_GD)), "scripts")
        if os.path.basename(_GD) == "lanes" and os.path.basename(os.path.dirname(_GD)) == ".staging"
        else _SD
    )
)
for _cand in (_PROD_SD, _SD):
    if _cand and _cand not in sys.path and os.path.isdir(_cand):
        sys.path.insert(0, _cand)

from _internal.nk_hook_gate.worker_fence_helpers import resolve_cli_owner_pid  # noqa: E402
from _internal.nk_hook_gate.worker_fence_state import (  # noqa: E402
    SCHEMA,
    check_worker_fence_cmd,
    check_worker_fence_write,
    issue_worker_fence,
    revoke_worker_fence,
    status_worker_fence,
)


def _read_stdin_obj() -> Dict[str, Any]:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("STDIN_NOT_OBJECT")
    return obj


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=f"NK Hub sovereign {SCHEMA} CLI", allow_abbrev=False)
    sub = p.add_subparsers(dest="action", required=True)
    for name in (
        "fence-issue",
        "fence-check-write",
        "fence-check-cmd",
        "fence-revoke",
        "fence-status",
    ):
        sp = sub.add_parser(name)
        sp.add_argument("--root", default=".")
        sp.add_argument("--hooks-dir", default="")
        sp.add_argument("--key-file", default="")
        sp.add_argument("--conv-id", default="")
        if name in ("fence-issue", "fence-revoke"):
            sp.add_argument("--require-key-match", action="store_true")
        if name == "fence-issue":
            sp.add_argument("--owner-pid", type=int, default=None)
        elif name == "fence-check-write":
            sp.add_argument("--target-path", required=True)
        elif name == "fence-check-cmd":
            sp.add_argument("--cmd", required=True)
    return p


def _emit(payload: Dict[str, Any], rc: int) -> int:
    sys.stdout.write(json.dumps(payload, sort_keys=True, ensure_ascii=True) + "\n")
    return rc


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    root = Path(args.root)
    hdir = Path(args.hooks_dir) if args.hooks_dir else None
    try:
        if args.action == "fence-issue":
            req = _read_stdin_obj()
            if args.owner_pid is not None:
                req["owner_pid"] = args.owner_pid
            elif req.get("owner_pid") is None:
                req["owner_pid"] = resolve_cli_owner_pid()
            return _emit(
                *issue_worker_fence(
                    root,
                    req,
                    hooks_dir=hdir,
                    key_file=args.key_file,
                    require_key_match=bool(args.require_key_match),
                )
            )
        if args.action == "fence-check-write":
            return _emit(
                *check_worker_fence_write(
                    root,
                    args.target_path,
                    conv_id=args.conv_id,
                    hooks_dir=hdir,
                    key_file=args.key_file,
                )
            )
        if args.action == "fence-check-cmd":
            return _emit(
                *check_worker_fence_cmd(
                    root, args.cmd, conv_id=args.conv_id, hooks_dir=hdir, key_file=args.key_file
                )
            )
        if args.action == "fence-revoke":
            return _emit(
                *revoke_worker_fence(
                    root,
                    _read_stdin_obj(),
                    hooks_dir=hdir,
                    key_file=args.key_file,
                    require_key_match=bool(args.require_key_match),
                )
            )
        return _emit(status_worker_fence(root, hooks_dir=hdir, key_file=args.key_file), 0)
    except (ValueError, OSError, PermissionError) as exc:
        return _emit({"ok": False, "schema": SCHEMA, "error_code": str(exc)[:64]}, 2)


__all__ = [
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
