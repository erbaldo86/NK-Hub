# -*- coding: utf-8 -*-
# [ROLE]: DECISIONS.md hash-chain verification, passive summary builder, and 5-layer PI shield.
"""
Catena crittografica DECISIONS.md, zero-truncation passive summary e 5-layer PI shield pure-stdlib
(-I -S).
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import stat
import unicodedata
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

GENESIS_SHA256: str = "0" * 64
_ADR_HEADER_RE = re.compile(r"^##\s+((?:ECO-)?ADR-\d{4}):\s+(.+?)\s*$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_VALID_ADR_STATUSES = frozenset({"PROPOSED", "ACCEPTED", "DEPRECATED", "SUPERSEDED", "REJECTED"})
_TAG_OR_COMMENT_RE = re.compile(r"<!--|-->|</?[A-Za-z][^>]*>")
_TAG_BLOCK_START = 0xE0000
_TAG_BLOCK_END = 0xE007F
_REQUIRED_META_KEYS = (
    "status",
    "date",
    "supersedes",
    "invariants",
    "prev_event_sha256",
    "event_sha256",
)
_OPTIONAL_META_KEYS = ("tier", "inherits", "profile", "scope")
_META_KEYS = _REQUIRED_META_KEYS + _OPTIONAL_META_KEYS


def _adr_numeric_id(adr_id: str) -> int:
    try:
        return int(str(adr_id).rsplit("-", 1)[-1])
    except (TypeError, ValueError):
        return 0


def _norm_eol(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def _safe_rel_posix(raw: Any) -> Optional[str]:
    clean = str(raw or "").strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    if not clean or clean.startswith("/") or ":" in clean or "\x00" in clean:
        return None
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..") or p.endswith((".", " ")) for p in parts):
        return None
    return "/".join(parts)


def _adr_prefix(adr_id: str) -> str:
    return "ECO-ADR-" if str(adr_id).startswith("ECO-ADR-") else "ADR-"


def compute_adr_event_sha256_record(record: Mapping[str, Any]) -> str:
    """Calcola lo SHA-256 canonico 64-hex da un dict evento ADR (supporta chiavi opzionali)."""
    payload: Dict[str, Any] = {
        "adr_id": str(record["adr_id"]).strip(),
        "title": str(record["title"]).strip(),
        "status": str(record["status"]).strip().upper(),
        "date": str(record["date"]).strip(),
        "supersedes": list(record.get("supersedes") or record.get("supersedes_list") or ()),
        "invariants": [dict(i) for i in (record.get("invariants") or ())],
        "prev_event_sha256": str(record["prev_event_sha256"]).strip().lower(),
        "body": _norm_eol(str(record.get("body") or "")).strip(),
    }
    for key in _OPTIONAL_META_KEYS:
        val = record.get(key)
        if val is not None:
            payload[key] = str(val).strip()
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(raw).hexdigest()


def compute_adr_event_sha256(
    adr_id: str,
    title: str,
    status: str,
    date: str,
    supersedes: Sequence[str],
    invariants: Sequence[Mapping[str, Any]],
    prev_event_sha256: str,
    body: str,
) -> str:
    """Calcola lo SHA-256 canonico 64-hex dell'evento ADR storico (8 campi base)."""
    return compute_adr_event_sha256_record(
        {
            "adr_id": adr_id,
            "title": title,
            "status": status,
            "date": date,
            "supersedes": supersedes,
            "invariants": invariants,
            "prev_event_sha256": prev_event_sha256,
            "body": body,
        }
    )


def _parse_supersedes(raw: str) -> List[str]:
    txt = (raw or "").strip()
    return (
        []
        if (not txt or txt.lower() in ("none", "null", "[]"))
        else [tok.strip().upper() for tok in txt.split(",") if tok.strip()]
    )


def _parse_meta_fields(lines: List[str], idx: int, adr_id: str) -> Tuple[Dict[str, str], int]:
    meta: Dict[str, str] = {}
    j = idx
    while j < len(lines) and not _ADR_HEADER_RE.match(lines[j]):
        s = lines[j].strip()
        if s.startswith("- ") and ":" in s[2:]:
            k, v = s[2:].split(":", 1)
            key = k.strip().lower()
            if key in _META_KEYS:
                meta[key] = v.strip()
                j += 1
                continue
        if not s and not meta:
            j += 1
            continue
        break
    missing = [k for k in _REQUIRED_META_KEYS if k not in meta]
    if missing:
        raise ValueError(f"Metadati ADR mancanti in {adr_id}: {missing}")
    return meta, j


def _parse_single_section(lines: List[str], header_idx: int) -> Tuple[Dict[str, Any], int]:
    m = _ADR_HEADER_RE.match(lines[header_idx])
    assert m is not None
    adr_id, title = m.group(1), m.group(2).strip()
    meta, body_start = _parse_meta_fields(lines, header_idx + 1, adr_id)
    j = body_start
    while j < len(lines) and not _ADR_HEADER_RE.match(lines[j]):
        j += 1
    try:
        invs = json.loads(meta["invariants"])
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON invariants invalido in {adr_id}: {exc}") from exc
    if not isinstance(invs, list) or not all(isinstance(x, dict) for x in invs):
        raise ValueError(f"invariants deve essere una lista di oggetti in {adr_id}")
    body = "\n".join(lines[body_start:j]).strip()
    entry: Dict[str, Any] = {
        "adr_id": adr_id,
        "title": title,
        "status": meta["status"].strip().upper(),
        "date": meta["date"].strip(),
        "supersedes_list": _parse_supersedes(meta["supersedes"]),
        "invariants": invs,
        "prev_event_sha256": meta["prev_event_sha256"].strip().lower(),
        "event_sha256": meta["event_sha256"].strip().lower(),
        "body": body,
        "start_line": header_idx + 1,
        "raw_section": "\n".join(lines[header_idx:j]).strip(),
    }
    for opt_key in _OPTIONAL_META_KEYS:
        if opt_key in meta:
            entry[opt_key] = meta[opt_key].strip()
    return entry, j


def parse_decisions_md(text: str) -> List[Dict[str, Any]]:
    """Analizza le sezioni ADR-NNNN da DECISIONS.md fallendo su metadati corrotti."""
    lines = _norm_eol(text).split("\n")
    entries: List[Dict[str, Any]] = []
    i = 0
    while i < len(lines):
        if _ADR_HEADER_RE.match(lines[i]):
            entry, i = _parse_single_section(lines, i)
            entries.append(entry)
        else:
            i += 1
    return entries


def _resolve_chain_anchor(
    entries: Sequence[Mapping[str, Any]],
    grandfather_through: int,
    grandfather_sha256: Optional[str],
) -> Tuple[int, str, List[str]]:
    if grandfather_through < 0:
        return 1, GENESIS_SHA256, [f"invalid_grandfather_through: {grandfather_through}"]
    start_num = grandfather_through + 1
    if grandfather_sha256 is not None:
        norm_gf = str(grandfather_sha256).strip().lower()
        if not _HEX64_RE.fullmatch(norm_gf):
            return start_num, GENESIS_SHA256, ["invalid_grandfather_sha256"]
        return start_num, norm_gf, []
    if grandfather_through == 0:
        return 1, GENESIS_SHA256, []
    first_prev = str(entries[0]["prev_event_sha256"]).strip().lower() if entries else ""
    if not _HEX64_RE.fullmatch(first_prev):
        return start_num, GENESIS_SHA256, ["invalid_grandfather_prev_sha256"]
    return start_num, first_prev, []


def verify_decisions_chain(
    text: str,
    *,
    grandfather_through: int = 0,
    grandfather_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Verifica ID sequenziali (ECO-)ADR-NNNN, status validi, prev_event_sha256 e event_sha256."""
    norm = _norm_eol(text).strip()
    if not norm:
        _, anchor_sha, anchor_errs = _resolve_chain_anchor(
            [], grandfather_through, grandfather_sha256
        )
        return {
            "valid": len(anchor_errs) == 0,
            "count": 0,
            "head_sha256": anchor_sha,
            "epoch8": anchor_sha[:8],
            "errors": anchor_errs,
            "entries": [],
        }
    try:
        entries = parse_decisions_md(norm)
    except ValueError as exc:
        return {
            "valid": False,
            "count": 0,
            "head_sha256": GENESIS_SHA256,
            "epoch8": GENESIS_SHA256[:8],
            "errors": [str(exc)],
            "entries": [],
        }
    if not entries:
        return {
            "valid": False,
            "count": 0,
            "head_sha256": GENESIS_SHA256,
            "epoch8": GENESIS_SHA256[:8],
            "errors": ["non_empty_file_zero_adrs"],
            "entries": [],
        }
    start_num, prev_sha, errors = _resolve_chain_anchor(
        entries, grandfather_through, grandfather_sha256
    )
    id_prefix = _adr_prefix(entries[0]["adr_id"])
    for idx, ent in enumerate(entries, start=start_num):
        exp_id = f"{id_prefix}{idx:04d}"
        if ent["adr_id"] != exp_id:
            errors.append(f"Sequenza ADR non valida: atteso {exp_id}, trovato {ent['adr_id']}")
        if ent["status"] not in _VALID_ADR_STATUSES:
            errors.append(f"invalid_adr_status in {ent['adr_id']}: {ent['status']}")
        if (
            not _HEX64_RE.fullmatch(ent["prev_event_sha256"])
            or ent["prev_event_sha256"] != prev_sha
        ):
            errors.append(f"prev_event_sha256 non valido in {ent['adr_id']}")
        recomp = compute_adr_event_sha256_record(ent)
        if not _HEX64_RE.fullmatch(ent["event_sha256"]) or ent["event_sha256"] != recomp:
            errors.append(f"event_sha256 tamper/mismatch in {ent['adr_id']}")
        prev_sha = ent["event_sha256"]
    return {
        "valid": len(errors) == 0,
        "count": len(entries),
        "head_sha256": prev_sha,
        "epoch8": prev_sha[:8],
        "errors": errors,
        "entries": entries,
    }


def _prefix_append_only_ok(prod_text: str, staged_text: str) -> bool:
    prod_prefix = _norm_eol(prod_text).rstrip()
    if not prod_prefix:
        return True
    stg_norm = _norm_eol(staged_text)
    return stg_norm.startswith(prod_prefix) and (
        len(stg_norm) == len(prod_prefix) or stg_norm[len(prod_prefix)] == "\n"
    )


def _new_entries_touch_invariants(
    prod_entries: Sequence[Dict[str, Any]], new_entries: Sequence[Dict[str, Any]]
) -> bool:
    inv_ids = {e["adr_id"] for e in prod_entries if e["invariants"]}
    if any(bool(e["invariants"]) for e in new_entries):
        return True
    return any(sid in inv_ids for e in new_entries for sid in e["supersedes_list"])


def verify_append_only_transition(prod_text: str, staged_text: str) -> Dict[str, Any]:
    """Verifica transizione append-only immutabile e classificazione anti-bypass A8 (I11/I12)."""
    stg_res, prod_res = verify_decisions_chain(staged_text), verify_decisions_chain(prod_text)
    errors = list(stg_res["errors"]) + (
        [f"prod:{e}" for e in prod_res["errors"]] if not prod_res["valid"] else []
    )
    append_only = _prefix_append_only_ok(prod_text, staged_text)
    if not append_only:
        errors.append("Prefisso append-only di DECISIONS.md modificato o troncato")
    new_entries = stg_res["entries"][len(prod_res["entries"]) :] if append_only else []
    touches_inv = _new_entries_touch_invariants(prod_res["entries"], new_entries)
    all_have_inv = bool(new_entries) and all(bool(e["invariants"]) for e in new_entries)
    valid = (len(errors) == 0) and stg_res["valid"]
    inv_ids = {e["adr_id"] for e in prod_res["entries"] if e["invariants"]}
    supersedes_inv = any(sid in inv_ids for e in new_entries for sid in e["supersedes_list"])
    tier_b_ok = bool(valid and append_only and all_have_inv and not supersedes_inv)
    return {
        "valid": valid,
        "append_only": append_only,
        "new_count": len(new_entries),
        "new_entries": new_entries,
        "prod_entries": prod_res["entries"],
        "touches_invariants": touches_inv,
        "tier_a_eligible": False,
        "tier_b_eligible": tier_b_ok,
        "head_sha256": stg_res["head_sha256"],
        "errors": errors,
    }


def _is_reparse_or_link(p: Union[Path, os.DirEntry[str]]) -> bool:
    try:
        st = os.lstat(p.path if isinstance(p, os.DirEntry) else p)
        return stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400) != 0
    except OSError:
        return True


def _read_effective_decisions(
    repo_root: Path, overlay_ctx: Optional[Tuple[Path, Path, Sequence[str]]] = None
) -> Tuple[Optional[str], str]:
    if overlay_ctx is not None:
        prod_root, stage_root, deleted_norm = overlay_ctx
        if "decisions.md" in {(_safe_rel_posix(x) or "").lower() for x in deleted_norm}:
            return None, "DECISIONS.md"
        stg_f = stage_root / "DECISIONS.md"
        if stg_f.is_file() and not _is_reparse_or_link(stg_f):
            return stg_f.read_text(encoding="utf-8-sig", errors="replace"), "DECISIONS.md"
        prod_f = prod_root / "DECISIONS.md"
        return (
            (prod_f.read_text(encoding="utf-8-sig", errors="replace"), "DECISIONS.md")
            if (prod_f.is_file() and not _is_reparse_or_link(prod_f))
            else (None, "DECISIONS.md")
        )
    dec_f = Path(repo_root) / "DECISIONS.md"
    return (
        (dec_f.read_text(encoding="utf-8-sig", errors="replace"), "DECISIONS.md")
        if (dec_f.is_file() and not _is_reparse_or_link(dec_f))
        else (None, "DECISIONS.md")
    )


def adr_epoch8(repo_root: Union[str, Path], decisions_text: Optional[str] = None) -> str:
    """Restituisce i primi 8 char hex dello head event_sha256 (o 00000000)."""
    text = (
        decisions_text
        if decisions_text is not None
        else (_read_effective_decisions(Path(repo_root))[0] or "")
    )
    res = verify_decisions_chain(text)
    return str(res["epoch8"]) if res["valid"] and res["count"] > 0 else GENESIS_SHA256[:8]


def format_clade_with_adr_epoch(clade_id: str, repo_root: Union[str, Path]) -> str:
    """Appende @adr_epoch8 al clade_id solo quando DECISIONS.md esiste in repo_root."""
    base = str(clade_id or "default").strip() or "default"
    if not (Path(repo_root) / "DECISIONS.md").is_file() or re.search(r"@[0-9a-f]{8}$", base):
        return base
    return f"{base}@{adr_epoch8(repo_root)}"


def _infer_next_adr_id(
    chain: Mapping[str, Any],
    *,
    tier: Optional[str],
    grandfather_through: int,
) -> str:
    entries = chain.get("entries") or []
    if entries:
        last_id = str(entries[-1]["adr_id"])
        pfx = _adr_prefix(last_id)
        return f"{pfx}{_adr_numeric_id(last_id) + 1:04d}"
    pfx = "ECO-ADR-" if str(tier or "").strip().lower() == "ecosystem" else "ADR-"
    return f"{pfx}{max(0, grandfather_through) + 1:04d}"


_BUILD_OPT_KEYS = frozenset(
    (*_OPTIONAL_META_KEYS, "adr_id", "grandfather_through", "grandfather_sha256")
)


def build_adr_entry_markdown(
    existing_text: str,
    *,
    title: str,
    decision: str,
    status: str = "ACCEPTED",
    supersedes: Sequence[str] = (),
    invariants: Sequence[Mapping[str, Any]] = (),
    date: Optional[str] = None,
    **options: Any,
) -> Tuple[str, str]:
    """Costruisce un nuovo blocco (ECO-)ADR hash-chained a partire da existing_text.

    Opzioni accettate: adr_id, tier, inherits, profile, scope,
    grandfather_through, grandfather_sha256.
    """
    unexpected = set(options) - _BUILD_OPT_KEYS
    if unexpected:
        raise TypeError(f"Opzioni build_adr_entry_markdown non valide: {sorted(unexpected)}")
    norm_st = status.strip().upper()
    if norm_st not in _VALID_ADR_STATUSES:
        raise ValueError(f"invalid_adr_status: {status!r}")
    gf_through = int(options.get("grandfather_through", 0) or 0)
    gf_sha = options.get("grandfather_sha256")
    opt_meta = {k: options.get(k) for k in _OPTIONAL_META_KEYS}
    chain = verify_decisions_chain(
        existing_text, grandfather_through=gf_through, grandfather_sha256=gf_sha
    )
    if not chain["valid"]:
        raise ValueError(f"Catena ADR esistente invalida: {chain['errors']}")
    next_id = options.get("adr_id") or _infer_next_adr_id(
        chain, tier=opt_meta["tier"], grandfather_through=gf_through
    )
    eff_date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    sup_list = [s.strip().upper() for s in supersedes if str(s).strip()]
    inv_list = [dict(i) for i in invariants]
    prev_sha = chain["head_sha256"]
    ev_sha = compute_adr_event_sha256_record(
        {
            "adr_id": next_id,
            "title": title,
            "status": status,
            "date": eff_date,
            "supersedes": sup_list,
            "invariants": inv_list,
            "prev_event_sha256": prev_sha,
            "body": decision,
            **opt_meta,
        }
    )
    sup_txt = ", ".join(sup_list) if sup_list else "none"
    inv_txt = json.dumps(inv_list, ensure_ascii=False, separators=(",", ":"))
    opt_lines = "".join(
        f"- {k}: {str(opt_meta[k]).strip()}\n"
        for k in _OPTIONAL_META_KEYS
        if opt_meta[k] is not None
    )
    section = (
        f"## {next_id}: {title.strip()}\n- status: {norm_st}\n- date: {eff_date}\n"
        f"- supersedes: {sup_txt}\n- invariants: {inv_txt}\n{opt_lines}"
        f"- prev_event_sha256: {prev_sha}\n"
        f"- event_sha256: {ev_sha}\n\n{_norm_eol(decision).strip()}\n"
    )
    return section, ev_sha


def _format_active_adr_index_line(entry: Mapping[str, Any], max_body_chars: int) -> str:
    title = " ".join(str(entry.get("title") or "").split())
    body = " ".join(str(entry.get("body") or "").split())
    snippet = body[:max_body_chars].rstrip() if max_body_chars > 0 else ""
    return f"{entry['adr_id']}: {title} | {snippet}" if snippet else f"{entry['adr_id']}: {title}"


def build_adr_passive_summary(
    raw_dec: str, *, max_body_chars: int = 90, max_recent: int = 5
) -> str:
    """Costruisce un indice compatto newest-first degli ADR ACCEPTED attivi
    (max_recent=5 default).
    """
    norm = _norm_eol(raw_dec).strip()
    if not norm:
        return ""
    chain = verify_decisions_chain(norm)
    if chain["valid"] and chain["count"] > 0:
        superseded = {
            sid
            for e in chain["entries"]
            if e["status"] == "ACCEPTED"
            for sid in e["supersedes_list"]
        }
        active = [
            e
            for e in reversed(chain["entries"])
            if e["status"] == "ACCEPTED" and e["adr_id"] not in superseded
        ]
        if active:
            kept = active[:max_recent] if max_recent > 0 else active
            lines = [_format_active_adr_index_line(e, max_body_chars) for e in kept]
            if max_recent > 0 and len(active) > max_recent:
                lines.append(f"... (+{len(active) - max_recent} active ADRs)")
            return "\n".join(lines)
    return norm[:1500]


def sanitize_adr_for_prompt(text: str) -> str:
    """5-layer Stored Prompt Injection shield su contenuti ADR (html x2, NFKC, Cf/Tags, tag/comment,
    envelope).
    """
    unescaped = html.unescape(html.unescape(text or ""))
    norm = unicodedata.normalize("NFKC", unescaped)
    stripped = "".join(
        ch
        for ch in norm
        if unicodedata.category(ch) != "Cf" and not (_TAG_BLOCK_START <= ord(ch) <= _TAG_BLOCK_END)
    )
    neutral = _TAG_OR_COMMENT_RE.sub(
        lambda m: m.group(0).replace("<", "[LT]").replace(">", "[GT]"), stripped
    )
    digest = hashlib.sha256(neutral.encode("utf-8")).hexdigest()
    return (
        f'<adr_passive_data sha256="{digest}" untrusted_data="true">\n'
        f"{neutral}\n"
        "</adr_passive_data>"
    )


__all__ = [
    "GENESIS_SHA256",
    "_META_KEYS",
    "_OPTIONAL_META_KEYS",
    "_REQUIRED_META_KEYS",
    "adr_epoch8",
    "build_adr_entry_markdown",
    "build_adr_passive_summary",
    "compute_adr_event_sha256",
    "compute_adr_event_sha256_record",
    "format_clade_with_adr_epoch",
    "parse_decisions_md",
    "sanitize_adr_for_prompt",
    "verify_append_only_transition",
    "verify_decisions_chain",
]
