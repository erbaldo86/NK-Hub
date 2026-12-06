"""Sincronizzazione atomica di nk_registry_manifest.json, SKILL_INDEX.md e plugin mirrors."""

from __future__ import annotations

import hashlib, json, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from _internal.nk_common.io import atomic_write_bytes, atomic_write_json, atomic_write_text
from _internal.nk_common.nvme_storage_guards import FailClosedNamedMutex
from _internal.nk_common.win32_mutex import create_or_open_named_mutex, release_win32_mutex  # noqa: F401
from _internal.nk_registry_indexer.scripts_and_agents import collect_internal_integrity_index
from _internal.nk_registry_indexer.shards import build_shards_and_slim_manifest, rehydrate_manifest_from_shards
from _internal.nk_registry_indexer.taxonomy import _DEFAULT_WORKSPACE_ROOT  # noqa: F401


def _strip_yaml_frontmatter(raw_text: str) -> str:
    """Rimuove il blocco YAML frontmatter iniziale se presente."""
    if not raw_text.startswith("---"):
        return raw_text
    lines = raw_text.splitlines(keepends=True)
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            return "".join(lines[idx + 1 :]).lstrip("\r\n")
    return raw_text


def _same_prod_bytes(write_to_staging: bool, dst: Path, prod: Path, payload: bytes) -> bool:
    if not write_to_staging or dst.exists() or not prod.is_file():
        return False
    try:
        return prod.read_bytes() == payload
    except OSError:
        return False


def _sync_single_agent_mirror(
    write_to_staging: bool, ws_root: Path, plugin_agents_dir: Path, name: str, src_bytes: bytes
) -> str:
    dst_ag = plugin_agents_dir / f"{name}.md"
    prod_ag = ws_root / ".agents" / "plugins" / "nk-gate" / "agents" / f"{name}.md"
    if _same_prod_bytes(write_to_staging, dst_ag, prod_ag, src_bytes):
        return str(prod_ag)
    plugin_agents_dir.mkdir(parents=True, exist_ok=True)
    if not dst_ag.exists() or dst_ag.read_bytes() != src_bytes:
        atomic_write_bytes(dst_ag, src_bytes)
    return str(dst_ag)


def _has_ssot_plugin_agent(
    self_obj: Any, source_roots: Tuple[Path, ...], name: str, deleted_paths: Set[str]
) -> bool:
    """Verifica se esiste gia un manifesto Single-SSOT in .agents/plugins/nk-gate/agents/."""
    rel_ssot = f".agents/plugins/nk-gate/agents/{name}.md"
    for src_root in source_roots:
        is_prod = src_root == self_obj.workspace_root and src_root != self_obj.stage_dir
        if is_prod and rel_ssot in deleted_paths:
            continue
        if (src_root / rel_ssot).is_file():
            return True
    return False


def _sync_dir_agent_mirrors(
    self_obj: Any, write_to_staging: bool, src_root: Path, source_roots: Tuple[Path, ...],
    plugin_agents_dir: Path, deleted_paths: Set[str], seen: Set[str], synced: List[str],
) -> None:
    agents_base = src_root / ".agents" / "agents"
    if not agents_base.is_dir():
        return
    is_prod_src = src_root == self_obj.workspace_root and src_root != self_obj.stage_dir
    for ag_dir in sorted(agents_base.iterdir()):
        if not ag_dir.is_dir() or ag_dir.name in seen:
            continue
        seen.add(ag_dir.name)
        if _has_ssot_plugin_agent(self_obj, source_roots, ag_dir.name, deleted_paths):
            continue
        if is_prod_src and f".agents/agents/{ag_dir.name}/agent.md" in deleted_paths:
            continue
        if (src_ag := ag_dir / "agent.md").is_file():
            synced.append(_sync_single_agent_mirror(write_to_staging, self_obj.workspace_root, plugin_agents_dir, ag_dir.name, src_ag.read_bytes()))


def _sync_agent_mirrors(
    self_obj: Any, write_to_staging: bool, source_roots: Tuple[Path, ...], plugin_agents_dir: Path, deleted_paths: Set[str]
) -> List[str]:
    synced, seen = [], set()
    for src_root in source_roots:
        _sync_dir_agent_mirrors(self_obj, write_to_staging, src_root, source_roots, plugin_agents_dir, deleted_paths, seen, synced)
    return synced


def sync_nk_gate_plugin_mirrors_impl(self, write_to_staging: bool, root_genome: Path) -> List[str]:
    """Sincronizza i mirror legacy di agent.md in .agents/plugins/nk-gate/agents/ se non gia Single-SSOT."""
    if write_to_staging:
        target_layer_root: Optional[Path] = self.stage_dir
        source_roots: Tuple[Path, ...] = (self.stage_dir, self.workspace_root)
    elif self._is_within_dir(root_genome, self.workspace_root):
        target_layer_root, source_roots = self.workspace_root, (self.workspace_root,)
    else:
        return []
    deleted_paths = self._load_staging_deleted_paths()
    plugin_base = target_layer_root / ".agents" / "plugins" / "nk-gate"
    return _sync_agent_mirrors(self, write_to_staging, source_roots, plugin_base / "agents", deleted_paths)


def _write_genome_bundle_unlocked(
    genome_dir: Path, shards_payload: Dict[str, str], manifest_json: str, md_content: str, check_unchanged: bool = False,
) -> None:
    """Scrive shards, nk_registry_manifest.json e SKILL_INDEX.md assumendo mutex gia' acquisito."""
    genome_dir.mkdir(parents=True, exist_ok=True)
    shards_dir = genome_dir / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    for s_name, s_json in shards_payload.items():
        s_path = shards_dir / s_name
        if not check_unchanged or not s_path.exists() or s_path.read_text(encoding="utf-8", errors="replace") != s_json:
            atomic_write_text(s_path, s_json)
    m_path = genome_dir / "nk_registry_manifest.json"
    if not check_unchanged or not m_path.exists() or m_path.read_text(encoding="utf-8", errors="replace") != manifest_json:
        atomic_write_text(m_path, manifest_json)
    sk_path = genome_dir / "SKILL_INDEX.md"
    if not check_unchanged or not sk_path.exists() or sk_path.read_text(encoding="utf-8", errors="replace") != md_content:
        atomic_write_text(sk_path, md_content)


def _sync_integrity_index_unlocked(self_obj: Any, write_to_staging: bool) -> bool:
    """Aggiorna internal_integrity_index.json sotto il mutex globale GenomeSync."""
    try:
        integrity_payload = collect_internal_integrity_index(
            self_obj.workspace_root, self_obj.stage_dir, self_obj._load_staging_deleted_paths(),
        )
        tgt_track = (self_obj.stage_dir if write_to_staging else self_obj.workspace_root) / "nk_tracking" / "internal_integrity_index.json"
        ok, _ = atomic_write_json(tgt_track, integrity_payload)
        return bool(ok)
    except (OSError, ValueError, TypeError, RuntimeError):
        return False


def _collect_ratchet_prev_counts(check_candidates: List[Path]) -> Tuple[int, int]:
    """Legge i conteggi massimi precedenti di skill e script dai manifest candidati."""
    prev_skills, prev_scripts = 0, 0
    for cand_manifest in check_candidates:
        if not cand_manifest.is_file():
            continue
        try:
            prev_data = json.loads(cand_manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
        if isinstance(prev_data, dict):
            prev_skills = max(prev_skills, len(prev_data.get("skills_index", {})))
            prev_scripts = max(prev_scripts, len(prev_data.get("scripts_index", {})))
    return prev_skills, prev_scripts


def _shards_sha256_match(shards_dir: Path, shards_payload: Optional[Dict[str, str]]) -> bool:
    """Verifica che gli shard su disco abbiano identico SHA-256 rispetto a shards_payload."""
    if shards_payload is None:
        return True
    if not shards_dir.is_dir():
        return False
    for s_name, s_json in shards_payload.items():
        s_path = shards_dir / s_name
        if not s_path.is_file():
            return False
        try:
            disk_sha = hashlib.sha256(s_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        except OSError:
            return False
        mem_sha = hashlib.sha256(s_json.encode("utf-8").replace(b"\r\n", b"\n")).hexdigest()
        if disk_sha != mem_sha:
            return False
    return True


def _can_preserve_manifest_ts(
    root_manifest_path: Path, existing_data: Dict[str, Any], slim_manifest: Dict[str, Any], shards_payload: Optional[Dict[str, str]],
) -> bool:
    curr_cmp = {k: v for k, v in slim_manifest.items() if k != "generated_at"}
    exist_cmp = {k: v for k, v in existing_data.items() if k != "generated_at"}
    return curr_cmp == exist_cmp and "generated_at" in existing_data and _shards_sha256_match(root_manifest_path.parent / "shards", shards_payload)


def _preserve_existing_generated_at(
    root_manifest_path: Path, slim_manifest: Dict[str, Any], shards_payload: Optional[Dict[str, str]] = None,
) -> None:
    """Preserva generated_at se manifesto slim e SHA-256 degli shard risultano identici."""
    if not root_manifest_path.exists():
        return
    try:
        existing_data = json.loads(root_manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return
    if isinstance(existing_data, dict) and _can_preserve_manifest_ts(root_manifest_path, existing_data, slim_manifest, shards_payload):
        slim_manifest["generated_at"] = existing_data["generated_at"]


def _resolve_cmp_manifest_path(write_to_staging: bool, target_manifest_path: Path, root_manifest_path: Path) -> Path:
    return target_manifest_path if (write_to_staging and target_manifest_path.exists()) else root_manifest_path


def _sync_mirrors_and_refresh_agents(
    self_obj: Any, manifest: Dict[str, Any], write_to_staging: bool, root_genome: Path,
) -> None:
    """Sincronizza i mirror plugin nk-gate e aggiorna native_agents_index se presenti."""
    if self_obj._sync_nk_gate_plugin_mirrors(write_to_staging=write_to_staging, root_genome=root_genome):
        manifest["native_agents_index"] = self_obj.scan_native_agents()


def _sync_under_genome_mutex(
    self_obj: Any, t0: float, root_genome: Path, write_to_staging: bool, sync_staging: bool, allow_ratchet_down: bool,
) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[Dict[str, Any], Dict[str, str], Path, Path]]]:
    """Esegue build_manifest, ratchet check e scrittura atomica sotto mutex GenomeSync."""
    manifest = self_obj.build_manifest()
    root_manifest_path = root_genome / "nk_registry_manifest.json"
    target_manifest_path = (self_obj.stage_dir / "nk_genome" / "nk_registry_manifest.json") if write_to_staging else root_manifest_path
    check_candidates: List[Path] = [target_manifest_path]
    if sync_staging:
        prod_manifest_path = self_obj.workspace_root / "nk_genome" / "nk_registry_manifest.json"
        if prod_manifest_path not in check_candidates:
            check_candidates.append(prod_manifest_path)

    prev_skills, prev_scripts = _collect_ratchet_prev_counts(check_candidates)
    new_skills, new_scripts = len(manifest.get("skills_index", {})), len(manifest.get("scripts_index", {}))
    if (new_skills < prev_skills or new_scripts < prev_scripts) and not allow_ratchet_down:
        return {
            "passed": False, "status": "RATCHET_BLOCKED", "error_code": "ERR_REGISTRY_RATCHET_DOWN",
            "prev_skills": prev_skills, "new_skills": new_skills, "prev_scripts": prev_scripts, "new_scripts": new_scripts,
            "sync_staging": bool(write_to_staging), "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }, None

    _sync_mirrors_and_refresh_agents(self_obj, manifest, write_to_staging, root_genome)
    slim_manifest, shards_payload = build_shards_and_slim_manifest(self_obj, manifest)
    cmp_manifest = _resolve_cmp_manifest_path(write_to_staging, target_manifest_path, root_manifest_path)
    _preserve_existing_generated_at(cmp_manifest, slim_manifest, shards_payload=shards_payload)
    md_content = self_obj.render_skill_index_markdown(manifest)
    manifest_json = json.dumps(slim_manifest, separators=(",", ":"), ensure_ascii=False) + "\n"

    primary_manifest_path, primary_skill_index_path = root_manifest_path, root_genome / "SKILL_INDEX.md"
    if write_to_staging:
        target_genome_dir = self_obj.stage_dir / "nk_genome"
        _write_genome_bundle_unlocked(target_genome_dir, shards_payload, manifest_json, md_content, check_unchanged=False)
        primary_manifest_path, primary_skill_index_path = target_genome_dir / "nk_registry_manifest.json", target_genome_dir / "SKILL_INDEX.md"
    if not write_to_staging:
        _write_genome_bundle_unlocked(root_genome, shards_payload, manifest_json, md_content, check_unchanged=True)

    _sync_integrity_index_unlocked(self_obj, write_to_staging)
    return None, (manifest, shards_payload, primary_manifest_path, primary_skill_index_path)


def sync_impl(self, sync_staging: bool = False, allow_ratchet_down: bool = False) -> Dict[str, Any]:
    """Genera manifest, shard, 6/6 mirror e indice integrita sotto mutex fail-closed."""
    t0 = time.perf_counter()
    root_genome, is_legacy = self.resolve_genome_dir(self.workspace_root)
    is_default_ws_staging = self.stage_dir.resolve() == (self.workspace_root / ".staging").resolve()
    write_to_staging = bool(sync_staging) or (self._explicit_stage_dir and not is_default_ws_staging)

    m_hash = hashlib.sha256(str(root_genome.resolve()).lower().encode("utf-8")).hexdigest()[:16]
    with FailClosedNamedMutex(f"Global\\NK_GenomeSync_{m_hash}", wait_ms=5000):
        ratchet_err, synced_bundle = _sync_under_genome_mutex(self, t0, root_genome, write_to_staging, sync_staging, allow_ratchet_down)
    if ratchet_err is not None or synced_bundle is None:
        return ratchet_err  # type: ignore[return-value]

    manifest, shards_payload, primary_manifest_path, primary_skill_index_path = synced_bundle
    type(self)._MANIFEST_CACHE.clear()
    self._last_verify_cache = None
    self._save_persistent_hash_cache(self.workspace_root)
    tetralogy_info = self.resolve_tetralogy_files(self.workspace_root)
    return {
        "status": "SYNCED", "passed": True, "sync_staging": bool(write_to_staging),
        "manifest_path": str(primary_manifest_path), "skill_index_path": str(primary_skill_index_path),
        "shards_written": sorted(shards_payload.keys()), "genome_dir": str(root_genome),
        "is_legacy_genome": is_legacy, "legacy_warning": tetralogy_info["warning"],
        "summary": manifest["summary"], "global_hygiene_profile": manifest["global_hygiene_profile"],
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def load_manifest_impl(self) -> Optional[Dict[str, Any]]:
    """Carica nk_registry_manifest.json e reidrata eventuali shard DOM-00..DOM-06."""
    candidates = (
        self.stage_dir / "nk_genome" / "nk_registry_manifest.json",
        self.workspace_root / "nk_genome" / "nk_registry_manifest.json",
        self.workspace_root / "genome" / "nk_registry_manifest.json",
    )
    for cand in candidates:
        if cand.exists() and cand.is_file():
            try:
                st = cand.stat()
                ckey = (str(cand), st.st_mtime_ns, st.st_size)
                if ckey in type(self)._MANIFEST_CACHE:
                    return type(self)._MANIFEST_CACHE[ckey]
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    if "shards" in data:
                        data = rehydrate_manifest_from_shards(cand, data)
                    type(self)._MANIFEST_CACHE[ckey] = data
                    return data
            except Exception:
                pass
    return None
