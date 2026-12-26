#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# [ROLE]: Pure-stdlib (-I -S) Dual-Track ADR chain verifier, invariant evaluator, and CLI facade.
"""
Motore Dual-Track ADR + RSI pure-stdlib (-I -S) per NK Hub (Core ABI: 1.0.0-Generation).
Modulo: scripts/adr_engine.py (Slim Facade lazy).
@domain_id: DOM-01
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional, Sequence

__nk_domain__: str = "DOM-01"
__nk_role__: str = "engine"
__nk_facade__: str = "adr_engine"

GENESIS_SHA256: str = "0" * 64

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
if _PROD_SD not in sys.path and os.path.isdir(_PROD_SD):
    sys.path.insert(0, _PROD_SD)

from _boot import boot_facade  # noqa: E402

boot_facade(__file__, pkg="adr_engine")
from _internal.nk_common import make_lazy_getattr  # noqa: E402

_LAZY_EXPORT_MAP: Dict[str, str] = {
    "_ADR_HEADER_RE": "_internal.adr_engine.chain_and_prompt",
    "_HEX64_RE": "_internal.adr_engine.chain_and_prompt",
    "_META_KEYS": "_internal.adr_engine.chain_and_prompt",
    "_TAG_BLOCK_END": "_internal.adr_engine.chain_and_prompt",
    "_TAG_BLOCK_START": "_internal.adr_engine.chain_and_prompt",
    "_TAG_OR_COMMENT_RE": "_internal.adr_engine.chain_and_prompt",
    "_VALID_ADR_STATUSES": "_internal.adr_engine.chain_and_prompt",
    "_is_reparse_or_link": "_internal.adr_engine.chain_and_prompt",
    "_new_entries_touch_invariants": "_internal.adr_engine.chain_and_prompt",
    "_norm_eol": "_internal.adr_engine.chain_and_prompt",
    "_parse_meta_fields": "_internal.adr_engine.chain_and_prompt",
    "_parse_single_section": "_internal.adr_engine.chain_and_prompt",
    "_parse_supersedes": "_internal.adr_engine.chain_and_prompt",
    "_prefix_append_only_ok": "_internal.adr_engine.chain_and_prompt",
    "_read_effective_decisions": "_internal.adr_engine.chain_and_prompt",
    "_safe_rel_posix": "_internal.adr_engine.chain_and_prompt",
    "adr_epoch8": "_internal.adr_engine.chain_and_prompt",
    "build_adr_entry_markdown": "_internal.adr_engine.chain_and_prompt",
    "build_adr_passive_summary": "_internal.adr_engine.chain_and_prompt",
    "compute_adr_event_sha256": "_internal.adr_engine.chain_and_prompt",
    "format_clade_with_adr_epoch": "_internal.adr_engine.chain_and_prompt",
    "parse_decisions_md": "_internal.adr_engine.chain_and_prompt",
    "sanitize_adr_for_prompt": "_internal.adr_engine.chain_and_prompt",
    "verify_append_only_transition": "_internal.adr_engine.chain_and_prompt",
    "verify_decisions_chain": "_internal.adr_engine.chain_and_prompt",
    "_AstCacheEntry": "_internal.adr_engine.invariants",
    "_GLOB_TOK_MAP": "_internal.adr_engine.invariants",
    "_GLOB_TOK_RE": "_internal.adr_engine.invariants",
    "_INV_TYPES": "_internal.adr_engine.invariants",
    "_LANE_ID_RE": "_internal.adr_engine.cli",
    "_SKIP_PARTS": "_internal.adr_engine.invariants",
    "_build_parser": "_internal.adr_engine.cli",
    "_build_py_map": "_internal.adr_engine.invariants",
    "_check_forbid_import": "_internal.adr_engine.invariants",
    "_check_forbid_path": "_internal.adr_engine.invariants",
    "_check_max_loc": "_internal.adr_engine.invariants",
    "_check_require_file": "_internal.adr_engine.invariants",
    "_check_single_forbid_import": "_internal.adr_engine.invariants",
    "_check_single_invariant": "_internal.adr_engine.invariants",
    "_collect_repo_files": "_internal.adr_engine.invariants",
    "_dispatch_cli": "_internal.adr_engine.cli",
    "_enqueue_or_collect_entry": "_internal.adr_engine.invariants",
    "_extract_call_import_targets": "_internal.adr_engine.invariants",
    "_find_forbidden_import_in_tree": "_internal.adr_engine.invariants",
    "_find_forbidden_import_line": "_internal.adr_engine.invariants",
    "_glob_match": "_internal.adr_engine.invariants",
    "_inv_err": "_internal.adr_engine.invariants",
    "_is_deleted_rel": "_internal.adr_engine.invariants",
    "_load_lane_deleted": "_internal.adr_engine.cli",
    "_parse_cli_invariants": "_internal.adr_engine.cli",
    "_parse_max_loc_bounds": "_internal.adr_engine.invariants",
    "_parse_py_entry": "_internal.adr_engine.invariants",
    "_run_cli_main": "_internal.adr_engine.cli",
    "_scan_dir_into_map": "_internal.adr_engine.invariants",
    "_scandir_sorted": "_internal.adr_engine.invariants",
    "_validate_adr_lane_id": "_internal.adr_engine.cli",
    "evaluate_adr_invariants": "_internal.adr_engine.invariants",
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __dir__() -> List[str]:
    """Espone i simboli pubblici lazy della facciata Dual-Track ADR Engine."""
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def __getattr__(name: str) -> Any:
    return _lazy_getattr(name)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entrypoint CLI pure-stdlib per Dual-Track ADR Engine."""
    from _internal.adr_engine.cli import main as _main_impl

    return _main_impl(argv)


__all__ = [
    "GENESIS_SHA256",
    "adr_epoch8",
    "build_adr_entry_markdown",
    "build_adr_passive_summary",
    "compute_adr_event_sha256",
    "evaluate_adr_invariants",
    "format_clade_with_adr_epoch",
    "main",
    "parse_decisions_md",
    "sanitize_adr_for_prompt",
    "verify_append_only_transition",
    "verify_decisions_chain",
]


if __name__ == "__main__":
    raise SystemExit(main())
