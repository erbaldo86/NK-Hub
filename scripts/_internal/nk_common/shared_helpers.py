# -*- coding: utf-8 -*-
"""Helper condivisi pure stdlib estratti per eliminare cloni AST esatti."""

from __future__ import annotations

import ast
import math
from typing import Any, Dict, Optional


def unpack_shard_intent_table(raw_intent_tbl: Any) -> Dict[str, Any]:
    """Espande il formato raggruppato _routes mantenendo eventuali voci dirette."""
    unpacked: Dict[str, Any] = {}
    if not isinstance(raw_intent_tbl, dict):
        return unpacked
    routes_grp = raw_intent_tbl.get("_routes")
    if isinstance(routes_grp, list):
        for item in routes_grp:
            if isinstance(item, list) and len(item) >= 3 and isinstance(item[2], list):
                for kw in item[2]:
                    unpacked[str(kw)] = [str(item[0]), str(item[1])]
    for kw, entry in raw_intent_tbl.items():
        if kw != "_routes":
            unpacked[kw] = entry
    return unpacked


def classify_decorator_role(stmt: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """Estrae il ruolo accessor (@property, setter, deleter, getter) dai decoratori."""
    for dec in stmt.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "property":
            return "property"
        if isinstance(dec, ast.Attribute) and dec.attr in ("setter", "deleter", "getter"):
            return dec.attr
    return ""


def is_valid_finite_score(val: Any) -> Optional[float]:
    """Convalida un valore numerico finito escludendo i booleani."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    num = float(val)
    return num if math.isfinite(num) else None
