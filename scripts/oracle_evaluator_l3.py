#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Valutatore DOM L3 e Oracolo E2E per NK Hub Generation 1.0.0-Generation.
Modulo: scripts/oracle_evaluator_l3.py.
@domain_id: DOM-04
Gestisce i void tag HTML5 e la chiusura implicita dei tag opzionali ripetuti.
"""

from __future__ import annotations

import importlib
import os
import sys
from typing import Any, Dict, List, Tuple

__nk_domain__: str = "DOM-04"
__nk_role__: str = "facade"
__nk_facade__: str = "oracle_evaluator_l3"

_CLI_FLAGS: Tuple[str, ...] = (
    "--actual",
    "--actual-file",
    "--expected",
    "--expected-file",
    "--html-file",
    "--json",
    "--root",
)

_SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
_PARENT_DIR = os.path.dirname(_SCRIPT_DIR)
_GRAND_DIR = os.path.dirname(_PARENT_DIR)
_GREAT_DIR = os.path.dirname(_GRAND_DIR)
if os.path.basename(_PARENT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(_GRAND_DIR, "scripts")
elif os.path.basename(_GRAND_DIR) == "lanes" and os.path.basename(_GREAT_DIR) == ".staging":
    _PROD_SCRIPTS_DIR = os.path.join(os.path.dirname(_GREAT_DIR), "scripts")
else:
    _PROD_SCRIPTS_DIR = _SCRIPT_DIR
_PATH_CANDS = (_PROD_SCRIPTS_DIR,) if _SCRIPT_DIR == _PROD_SCRIPTS_DIR else (_PROD_SCRIPTS_DIR, _SCRIPT_DIR)
for _cand_dir in _PATH_CANDS:
    if _cand_dir and _cand_dir not in sys.path and os.path.isdir(_cand_dir):
        sys.path.insert(0, _cand_dir)
_STG_INT_DIR = os.path.join(_SCRIPT_DIR, "_internal")
_STG_NKC_DIR = os.path.join(_STG_INT_DIR, "nk_common")
if _SCRIPT_DIR != _PROD_SCRIPTS_DIR and os.path.isdir(_STG_NKC_DIR):
    import _internal as _stg_int, _internal.nk_common as _stg_nkc

    for _pkg_obj, _stg_dir in ((_stg_int, _STG_INT_DIR), (_stg_nkc, _STG_NKC_DIR)):
        _cur_p = list(getattr(_pkg_obj, "__path__", ()))
        _pkg_obj.__path__ = [_stg_dir] + [p for p in _cur_p if os.path.normcase(p) != os.path.normcase(_stg_dir)]

from _internal.nk_common.facade_boot import init_nk_facade, make_lazy_getattr  # noqa: E402

init_nk_facade(__file__, pkg="oracle_evaluator_l3")
import _internal.oracle_evaluator_l3  # noqa: E402, F401

_LAZY_EXPORT_MAP: Dict[str, Tuple[str, str]] = {
    "_scripts_dir": ("_internal.oracle_evaluator_l3.models_and_dom", "_scripts_dir"),
    "_root_dir": ("_internal.oracle_evaluator_l3.models_and_dom", "_root_dir"),
    "HTML5_VOID_TAGS": ("_internal.oracle_evaluator_l3.models_and_dom", "HTML5_VOID_TAGS"),
    "ALLOWED_HTML_EXTENSIONS": ("_internal.oracle_evaluator_l3.models_and_dom", "ALLOWED_HTML_EXTENSIONS"),
    "ALLOWED_EXPECTED_EXTENSIONS": ("_internal.oracle_evaluator_l3.models_and_dom", "ALLOWED_EXPECTED_EXTENSIONS"),
    "_HTML5_CLOSES_OPEN_P": ("_internal.oracle_evaluator_l3.models_and_dom", "_HTML5_CLOSES_OPEN_P"),
    "_NON_HTML_EXT_RE": ("_internal.oracle_evaluator_l3.models_and_dom", "_NON_HTML_EXT_RE"),
    "_FENCED_HTML_BLOCK_RE": ("_internal.oracle_evaluator_l3.models_and_dom", "_FENCED_HTML_BLOCK_RE"),
    "_MD_HEADING_RE": ("_internal.oracle_evaluator_l3.models_and_dom", "_MD_HEADING_RE"),
    "_MD_PAIRED_HTML_RE": ("_internal.oracle_evaluator_l3.models_and_dom", "_MD_PAIRED_HTML_RE"),
    "_MD_ID_TOKEN_RE": ("_internal.oracle_evaluator_l3.models_and_dom", "_MD_ID_TOKEN_RE"),
    "_MD_TAG_TOKEN_RE": ("_internal.oracle_evaluator_l3.models_and_dom", "_MD_TAG_TOKEN_RE"),
    "_MD_QUOTED_TEXT_RE": ("_internal.oracle_evaluator_l3.models_and_dom", "_MD_QUOTED_TEXT_RE"),
    "_MD_BULLET_PREFIX_RE": ("_internal.oracle_evaluator_l3.models_and_dom", "_MD_BULLET_PREFIX_RE"),
    "DOMNode": ("_internal.oracle_evaluator_l3.models_and_dom", "DOMNode"),
    "DOMDeltaItem": ("_internal.oracle_evaluator_l3.models_and_dom", "DOMDeltaItem"),
    "DOMEvaluationReport": ("_internal.oracle_evaluator_l3.models_and_dom", "DOMEvaluationReport"),
    "_DOMBuilderParser": ("_internal.oracle_evaluator_l3.models_and_dom", "_DOMBuilderParser"),
    "_collect_dom_index": ("_internal.oracle_evaluator_l3.models_and_dom", "_collect_dom_index"),
    "_extract_candidate_file_str": ("_internal.oracle_evaluator_l3.gate_validators", "_extract_candidate_file_str"),
    "_has_traversal_segment": ("_internal.oracle_evaluator_l3.gate_validators", "_has_traversal_segment"),
    "_looks_like_disallowed_file_reference": ("_internal.oracle_evaluator_l3.gate_validators", "_looks_like_disallowed_file_reference"),
    "_expected_kind_from_path": ("_internal.oracle_evaluator_l3.gate_validators", "_expected_kind_from_path"),
    "_read_validated_html_file": ("_internal.oracle_evaluator_l3.gate_validators", "_read_validated_html_file"),
    "_read_validated_expected_file": ("_internal.oracle_evaluator_l3.gate_validators", "_read_validated_expected_file"),
    "resolve_html_source": ("_internal.oracle_evaluator_l3.gate_validators", "resolve_html_source"),
    "resolve_expected_source": ("_internal.oracle_evaluator_l3.gate_validators", "resolve_expected_source"),
    "_extract_markdown_expectations": ("_internal.oracle_evaluator_l3.gate_validators", "_extract_markdown_expectations"),
    "DOMOracleEvaluator": ("_internal.oracle_evaluator_l3.evaluator_core", "DOMOracleEvaluator"),
    "_build_cli_parser": ("_internal.oracle_evaluator_l3.cli", "_build_cli_parser"),
    "reconfigure_streams": ("_internal.nk_common.paths", "reconfigure_streams"),
}

_lazy_getattr = make_lazy_getattr(_LAZY_EXPORT_MAP, globals(), __name__)


def __getattr__(name: str) -> Any:
    """Risolve pigramente i simboli esportati da _internal.oracle_evaluator_l3."""
    return _lazy_getattr(name)


def __dir__() -> List[str]:
    """Elenca i simboli pubblici ed esportati pigramente dalla facciata."""
    return sorted(set(globals()) | set(_LAZY_EXPORT_MAP))


def main() -> int:
    """Punto di ingresso CLI per il valutatore DOM L3."""
    init_nk_facade(__file__, pkg="oracle_evaluator_l3")
    return importlib.import_module("_internal.oracle_evaluator_l3.cli").main()


if __name__ == "__main__":
    sys.exit(main())
