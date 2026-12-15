# -*- coding: utf-8 -*-
"""Generazione deterministica mutanti AST e audit mutazione NVMe con WorkerBudgetSlot condiviso."""

from __future__ import annotations

import ast
import contextlib
import copy
import hashlib
import itertools
import queue
import shutil
import tempfile
import time
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, ConfigDict

from _internal.builder_mutation_gate import (
    MutantOutcome,
    MutationGateReport,
    OP_ORDER,
    _build_baseline_abort_report,
    _build_final_gate_report,
    _build_vacuous_pass_report,
    _parse_ast_cached,
    _prepare_target_source,
    _rank_hotspot_nodes,
    _run_pytest_fail_fast,
    _strip_docstring_stmts,
    _unique_func_qname,
    apply_node_mutation,
    get_repo_snapshot_cache,  # noqa: F401
    is_boundary_context,  # noqa: F401
    is_ignored_scope_node,
    is_path_div_binop,  # noqa: F401
    is_path_expr,  # noqa: F401
    iter_owned_children,
    match_operator_for_node,
    replace_unary_not_child,  # noqa: F401
    select_hotspot_functions,
)
from _internal.dast_sandbox_runner.sandbox_fs import _resolve_confined_sandbox_path
from _internal.nk_common.command_ledger import WorkerBudgetSlot, sign_report_payload
from _internal.nk_common.io import atomic_write_bytes, compute_staging_manifest_sha256
from _internal.nk_common.isolated_test_runner import mirror_workspace_to_nvme, safe_rmtree
from _internal.nk_common.paths import resolve_staging_dir

_OP_ORDER = OP_ORDER
_WorkerSlot = NamedTuple("_WorkerSlot", [("slot_id", int), ("workspace_dir", Path), ("basetemp_dir", Path)])


class MutantSpec(BaseModel):
    """Specifica immutabile di un singolo mutante AST differenziale."""

    model_config = ConfigDict(strict=True, extra="forbid")
    mutant_id: str
    operator: str
    rel_path: str
    function_name: str
    line_number: int
    original_snippet: str
    mutated_snippet: str
    mutated_source: str


def _iter_func_nodes(tree: ast.AST) -> List[Tuple[str, ast.AST]]:
    """Elenca in ordine deterministico i nodi funzione/metodo con chiave univoca."""
    found: List[Tuple[str, ast.AST]] = []
    seen: Set[str] = set()

    def _visit(body: List[ast.stmt], prefix: str) -> None:
        for stmt in body:
            if isinstance(stmt, ast.ClassDef):
                nxt = f"{prefix}.{stmt.name}" if prefix else stmt.name
                _visit(stmt.body, nxt)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qname = _unique_func_qname(stmt, prefix, seen)
                found.append((qname, stmt))
                _visit(stmt.body, qname)

    if isinstance(tree, ast.Module):
        _visit(tree.body, "")
    return found


def _dump_func_executable(stmt: ast.AST) -> str:
    """Serializza AST della funzione ignorando la sola docstring iniziale."""
    cloned = copy.copy(stmt)
    if hasattr(cloned, "body"):
        cloned.body = _strip_docstring_stmts(getattr(stmt, "body", []))
    return ast.dump(cloned, include_attributes=False)


def _collect_func_dumps(tree: ast.AST) -> Dict[str, str]:
    """Mappa il nome qualificato univoco di ogni funzione al dump AST eseguibile."""
    return {qname: _dump_func_executable(stmt) for qname, stmt in _iter_func_nodes(tree)}


def _strip_stmt_docstrings_recursive(stmt: ast.stmt) -> ast.stmt:
    if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return copy.copy(stmt)
    cloned = copy.copy(stmt)
    stripped = _strip_docstring_stmts(stmt.body)
    cloned.body = [_strip_stmt_docstrings_recursive(sub) for sub in stripped]
    return cloned


def _dump_module_executable(tree: ast.Module) -> str:
    """Serializza il modulo AST ignorando docstring di modulo, classi e funzioni."""
    cloned = copy.copy(tree)
    cloned.body = [_strip_stmt_docstrings_recursive(st) for st in _strip_docstring_stmts(tree.body)]
    return ast.dump(cloned, include_attributes=False)


def has_executable_python_diff(pre_code: Optional[str], post_code: str) -> bool:
    """True se tra pre_code e post_code esiste una modifica AST eseguibile non limitata a docstring."""
    post_tree = _parse_ast_cached(post_code)
    if post_tree is None:
        return True
    if pre_code is None or not pre_code.strip():
        return bool(_strip_docstring_stmts(post_tree.body))
    pre_tree = _parse_ast_cached(pre_code)
    if pre_tree is None:
        return True
    return _dump_module_executable(pre_tree) != _dump_module_executable(post_tree)


def find_touched_functions(pre_code: Optional[str], post_code: str) -> Set[str]:
    """Restituisce i nomi qualificati delle funzioni aggiunte o modificate rispetto a pre_code."""
    post_tree = _parse_ast_cached(post_code)
    if post_tree is None:
        return set()
    post_dumps = _collect_func_dumps(post_tree)
    if pre_code is None or not pre_code.strip():
        return set(post_dumps.keys())
    pre_tree = _parse_ast_cached(pre_code)
    if pre_tree is None:
        return set(post_dumps.keys())
    pre_dumps = _collect_func_dumps(pre_tree)
    return {q for q, dump_s in post_dumps.items() if pre_dumps.get(q) != dump_s}


def _iter_owned_body_nodes(func_node: ast.AST) -> List[Tuple[int, ast.AST, Optional[ast.AST]]]:
    """Elenca i nodi AST nel corpo escludendo docstring, firme, type annotations e sotto-scope."""
    body = _strip_docstring_stmts(getattr(func_node, "body", []))
    items: List[Tuple[int, ast.AST, Optional[ast.AST]]] = []
    stack: List[Tuple[ast.AST, Optional[ast.AST]]] = [(stmt, func_node) for stmt in reversed(body)]
    while stack:
        node, parent = stack.pop()
        if is_ignored_scope_node(node):
            continue
        items.append((len(items), node, parent))
        for child in reversed(iter_owned_children(node)):
            stack.append((child, node))
    return items


def _match_operator_for_node(node: ast.AST, parent: Optional[ast.AST]) -> Optional[str]:
    """Classifica il singolo nodo AST in una delle 8 famiglie tramite tabella lookup."""
    return match_operator_for_node(node, parent)


def _apply_node_mutation(node: ast.AST, op_name: str, parent: Optional[ast.AST] = None) -> str:
    """Applica in-place la mutazione richiesta restituendo lo snippet mutato."""
    return apply_node_mutation(node, op_name, parent=parent)


def _select_round_robin(
    buckets: Dict[str, List[Tuple[str, int, ast.AST]]], limit: int,
) -> List[Tuple[str, str, int, ast.AST]]:
    """Seleziona fino a limit candidati in round-robin tra le famiglie di mutazione."""
    selected: List[Tuple[str, str, int, ast.AST]] = []
    cursors: Dict[str, int] = {op: 0 for op in _OP_ORDER}
    while len(selected) < limit:
        progressed = False
        for op_name in _OP_ORDER:
            items = buckets.get(op_name, [])
            idx = cursors[op_name]
            if idx < len(items):
                qname, node_idx, orig_node = items[idx]
                selected.append((op_name, qname, node_idx, orig_node))
                cursors[op_name] = idx + 1
                progressed = True
                if len(selected) >= limit:
                    break
        if not progressed:
            break
    return selected


def _materialize_mutant(
    base_tree: ast.AST, rel_path: str, post_code: str, seq_no: int, op_name: str,
    qname: str, node_idx: int, orig_node: ast.AST,
) -> Optional[MutantSpec]:
    """Crea una copia AST mutata, verifica la compilabilita syntax e restituisce MutantSpec."""
    _ = post_code
    mut_tree = copy.deepcopy(base_tree)
    target_fn = next((fn for name, fn in _iter_func_nodes(mut_tree) if name == qname), None)
    if target_fn is None:
        return None
    owned_nodes = _iter_owned_body_nodes(target_fn)
    if node_idx >= len(owned_nodes):
        return None
    orig_unparsed = ast.unparse(base_tree)
    _, mut_node, mut_parent = owned_nodes[node_idx]
    orig_snip = ast.unparse(orig_node)
    mut_snip = _apply_node_mutation(mut_node, op_name, parent=mut_parent)
    ast.fix_missing_locations(mut_tree)
    mut_src = ast.unparse(mut_tree)
    if mut_src == orig_unparsed or _parse_ast_cached(mut_src) is None:
        return None
    return MutantSpec(
        mutant_id=f"MUT-{seq_no:02d}-{op_name}", operator=op_name, rel_path=rel_path,
        function_name=qname, line_number=int(getattr(orig_node, "lineno", 1)),
        original_snippet=orig_snip[:160], mutated_snippet=mut_snip[:160], mutated_source=mut_src + "\n",
    )


def generate_differential_mutants(
    rel_path: str, pre_code: Optional[str], post_code: str, *, max_mutants: int = 8,
) -> List[MutantSpec]:
    """Genera fino a max_mutants mutanti AST deterministici sulle sole funzioni modificate."""
    cap = max(0, min(int(max_mutants), 8))
    if cap == 0 or not (touched := find_touched_functions(pre_code, post_code)):
        return []
    if (post_tree := _parse_ast_cached(post_code)) is None:
        return []
    buckets: Dict[str, List[Tuple[str, int, ast.AST]]] = {op: [] for op in _OP_ORDER}
    for qname, fn_node in _iter_func_nodes(post_tree):
        if qname not in touched:
            continue
        for node_idx, node, parent in _iter_owned_body_nodes(fn_node):
            if (op_name := _match_operator_for_node(node, parent)) is not None:
                buckets[op_name].append((qname, node_idx, node))
    mutants: List[MutantSpec] = []
    for op_name, qname, node_idx, orig_node in _select_round_robin(buckets, cap * 2):
        spec = _materialize_mutant(post_tree, rel_path, post_code, len(mutants) + 1, op_name, qname, node_idx, orig_node)
        if spec is not None:
            mutants.append(spec)
            if len(mutants) >= cap:
                break
    return mutants


def _collect_hotspot_buckets(fn_node: ast.AST, qname: str) -> Dict[str, List[Tuple[str, int, ast.AST]]]:
    """Raccoglie i nodi mutabili di una funzione hotspot raggruppati per operatore."""
    buckets: Dict[str, List[Tuple[str, int, ast.AST]]] = {op: [] for op in _OP_ORDER}
    for node_idx, node, parent in _iter_owned_body_nodes(fn_node):
        if (op_name := _match_operator_for_node(node, parent)) is not None:
            buckets[op_name].append((qname, node_idx, node))
    return buckets


def generate_audit_mutants(rel_path: str, post_code: str, *, max_audit_mutants: int = 16) -> List[MutantSpec]:
    """Genera fino a 16 mutanti AST prioritari sulle funzioni hotspot del modulo."""
    if (cap := min(int(max_audit_mutants), 16)) <= 0 or (post_tree := _parse_ast_cached(post_code)) is None:
        return []
    picks: List[Tuple[str, str, int, ast.AST]] = []
    for qname, fn_node in _rank_hotspot_nodes(post_tree):
        picks.extend(_select_round_robin(_collect_hotspot_buckets(fn_node, qname), cap * 2))
        if len(picks) >= cap * 2:
            break
    mutants: List[MutantSpec] = []
    for op_name, qname, node_idx, orig_node in picks:
        if (spec := _materialize_mutant(post_tree, rel_path, post_code, len(mutants) + 1, op_name, qname, node_idx, orig_node)) is None:
            continue
        mutants.append(spec)
        if len(mutants) >= cap:
            break
    return mutants


def _purge_target_pyc(target_path: Path) -> int:
    pdir = target_path.parent / "__pycache__"
    cands = [p for p in list(pdir.glob(f"{target_path.stem}.*.pyc")) + [pdir / f"{target_path.stem}.pyc"] if p.is_file()] if pdir.is_dir() else []
    for pyc_f in cands:
        pyc_f.unlink(missing_ok=True)
    return len(cands)


def _try_restore_once(target_path: Path, orig_bytes: bytes, orig_sha: str) -> Optional[str]:
    ok, err = atomic_write_bytes(target_path, orig_bytes, fsync_data=False)
    if not ok or not target_path.is_file():
        return err or "write_failed"
    rest_sha = hashlib.sha256(target_path.read_bytes()).hexdigest()
    return None if rest_sha == orig_sha else f"sha256_mismatch:{rest_sha}!={orig_sha}"


def _restore_slot_target(target_path: Path, orig_bytes: bytes, orig_sha: str, rel_target: str) -> None:
    last_err = "write_failed"
    try:
        for _ in range(2):
            if (last_err := _try_restore_once(target_path, orig_bytes, orig_sha) or "") == "":
                return
        raise RuntimeError(f"Slot restore failed for {rel_target}: {last_err}")
    finally:
        _purge_target_pyc(target_path)


def _sign_report_model(rep: MutationGateReport, ws_root: Path, stg_dir: Path, lane_id: Optional[str]) -> MutationGateReport:
    """Allega la firma HMAC-SHA256 dominio 'mut' a MutationGateReport."""
    excl = lane_id is None and stg_dir.name == ".staging"
    stg_sha = compute_staging_manifest_sha256(stg_dir, exclude_lanes=excl) if stg_dir.is_dir() else ""
    signed = sign_report_payload("mut", rep.model_dump(exclude={"report_signature"}), ws_root, stg_sha)
    return rep.model_copy(update={"report_signature": signed["report_signature"]})


def _collect_audit_futures(futs: Sequence[Future[MutantOutcome]], total_budget_sec: float, t0: float) -> Tuple[List[MutantOutcome], bool, Optional[str]]:
    outcomes, budget_exhausted, err_msg = [], False, None
    for fut in futs:
        if (rem := total_budget_sec - (time.perf_counter() - t0)) <= 0 and not fut.done():
            budget_exhausted = True
            break
        try:
            outcomes.append(fut.result(timeout=max(0.01, rem)))
        except FuturesTimeoutError:
            budget_exhausted = True
            break
        except (OSError, RuntimeError, ValueError) as exc:
            err_msg = str(exc)
            break
    if budget_exhausted or err_msg is not None:
        for fut in futs:
            fut.cancel()
    return outcomes, budget_exhausted, err_msg


class SharedBaseNVMeWorkerPool:
    """Pool NVMe persistente con 1 mirror base e slot riutilizzabili sotto WorkerBudgetSlot."""

    def __init__(self, workspace_root: Path | str, *, stage_dir: Optional[Path | str] = None, workers: int = 4, lane_id: Optional[str] = None, overlay_staging: bool = True) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.stage_dir, self.lane_id = resolve_staging_dir(self.workspace_root, lane_id=lane_id, staging_dir=stage_dir) if (lane_id is not None or stage_dir is not None) else ((self.workspace_root / ".staging").resolve(), None)
        self._budget_slot = WorkerBudgetSlot(requested=max(1, min(int(workers), 4)))
        self._budget_slot.__enter__()
        self.workers, self._closed, self._run_seq = max(1, min(int(self._budget_slot.workers), 4)), False, itertools.count(1)
        self._pending_futures, self._slot_queue = [], queue.Queue()
        self.slots, self._executor, self._base_root, self._slots_root = [], None, None, None
        self._slot_replace_error: Optional[str] = None
        try:
            self.base_dir = mirror_workspace_to_nvme(self.workspace_root, staging_dir=self.stage_dir, prefix="nk_audit_base_", apply_overlay=bool(overlay_staging), mirror_siblings=False, lane_id=self.lane_id)
            self._base_root, self._slots_root = self.base_dir.parent, Path(tempfile.mkdtemp(prefix="nk_audit_slots_")).resolve()
            for idx in range(self.workers):
                slot_ws, slot_bt = self._slots_root / f"slot_{idx}" / self.base_dir.name, self._slots_root / f"slot_{idx}" / "basetemp"
                shutil.copytree(self.base_dir, slot_ws, dirs_exist_ok=True, copy_function=shutil.copyfile)
                slot_bt.mkdir(parents=True, exist_ok=True)
                slot = _WorkerSlot(idx, slot_ws, slot_bt)
                self.slots.append(slot)
                self._slot_queue.put(slot)
            self._executor = ThreadPoolExecutor(max_workers=self.workers)
        except (OSError, ValueError, RuntimeError):
            self.close()
            raise

    def __enter__(self) -> SharedBaseNVMeWorkerPool:
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for fut in self._pending_futures:
            fut.cancel()
        self._pending_futures.clear()
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._executor = None
        for d in (self._slots_root, self._base_root):
            if d is not None:
                safe_rmtree(d)
        self._budget_slot.__exit__(None, None, None)

    def _discard_and_replace_dirty_slot(self, slot: _WorkerSlot) -> None:
        """Scarta uno slot contaminato e rigenera un clone pulito dal base mirror senza deadlock."""
        safe_rmtree(slot.workspace_dir.parent)
        if self._closed or self._slots_root is None or self.base_dir is None:
            self._slot_queue.put(_WorkerSlot(-1, slot.workspace_dir, slot.basetemp_dir))
            return
        try:
            idx = slot.slot_id
            slot_ws = self._slots_root / f"slot_{idx}" / self.base_dir.name
            slot_bt = self._slots_root / f"slot_{idx}" / "basetemp"
            shutil.copytree(self.base_dir, slot_ws, dirs_exist_ok=True, copy_function=shutil.copyfile)
            slot_bt.mkdir(parents=True, exist_ok=True)
            self._slot_queue.put(_WorkerSlot(idx, slot_ws, slot_bt))
        except (OSError, ValueError) as exc:
            self._slot_replace_error = str(exc)
            self._slot_queue.put(_WorkerSlot(-1, slot.workspace_dir, slot.basetemp_dir))

    @contextlib.contextmanager
    def _checkout_slot(self, prefix: str) -> Iterator[Tuple[_WorkerSlot, Path]]:
        if self._closed:
            raise RuntimeError("SharedBaseNVMeWorkerPool is closed")
        slot, run_bt, slot_dirty = self._slot_queue.get(), None, False
        if slot.slot_id < 0:
            self._slot_queue.put(slot)
            raise RuntimeError(self._slot_replace_error or "SharedBaseNVMeWorkerPool slot unavailable")
        try:
            run_bt = slot.basetemp_dir / f"{prefix}_{next(self._run_seq)}"
            run_bt.mkdir(parents=True, exist_ok=True)
            yield slot, run_bt
        except BaseException:
            slot_dirty = True
            raise
        finally:
            if run_bt is not None:
                safe_rmtree(run_bt)
            if slot_dirty:
                self._discard_and_replace_dirty_slot(slot)
            else:
                self._slot_queue.put(slot)

    def run_baseline(self, test_targets: Sequence[str], run_pytest_fn: Callable[..., Tuple[int, float]], timeout_sec: float) -> Tuple[int, float]:
        with self._checkout_slot("base") as (slot, run_bt):
            return run_pytest_fn(slot.workspace_dir, test_targets, run_bt, timeout_sec)

    def run_mutant(self, rel_target: str, mut: MutantSpec, test_targets: Sequence[str], run_pytest_fn: Callable[..., Tuple[int, float]], timeout_sec: float) -> MutantOutcome:
        with self._checkout_slot("mut") as (slot, run_bt):
            target_path = _resolve_confined_sandbox_path(slot.workspace_dir, rel_target)
            orig_bytes = target_path.read_bytes()
            orig_sha = hashlib.sha256(orig_bytes).hexdigest()
            try:
                ok, err = atomic_write_bytes(target_path, mut.mutated_source.encode("utf-8"), fsync_data=False)
                if not ok:
                    raise OSError(f"Atomic write failed for {mut.mutant_id}: {err}")
                _purge_target_pyc(target_path)
                rc, dur = run_pytest_fn(slot.workspace_dir, test_targets, run_bt, timeout_sec)
            finally:
                _restore_slot_target(target_path, orig_bytes, orig_sha, rel_target)
            is_to = rc in (-1, 124)
            return MutantOutcome(mutant_id=mut.mutant_id, operator=mut.operator, function_name=mut.function_name, line_number=mut.line_number, killed=(rc == 1), exit_code=rc, timed_out=is_to, crashed=(rc not in (0, 1) and not is_to), duration_sec=dur)

    def evaluate_mutants(self, rel_target: str, mutants: List[MutantSpec], test_targets: Sequence[str], run_pytest_fn: Callable[..., Tuple[int, float]], per_mutant_timeout: float, total_budget_sec: float, t0: float) -> Tuple[List[MutantOutcome], bool, Optional[str]]:
        if self._executor is None or self._closed:
            return [], bool(mutants), "SharedBaseNVMeWorkerPool is closed"
        futs, early_budget = [], False
        for mut in mutants:
            if (time.perf_counter() - t0) >= total_budget_sec:
                early_budget = True
                break
            fut = self._executor.submit(self.run_mutant, rel_target, mut, test_targets, run_pytest_fn, per_mutant_timeout)
            futs.append(fut)
            self._pending_futures.append(fut)
        outcomes, fut_budget, err_msg = _collect_audit_futures(futs, total_budget_sec, t0)
        return outcomes, (early_budget or fut_budget), err_msg


def _execute_pool_audit(pool: SharedBaseNVMeWorkerPool, stg_dir: Path, rel_target: str, hotspots: List[str], mutants: List[MutantSpec], test_targets: Sequence[str], pytest_cb: Callable[..., Tuple[int, float]], min_kill_rate: float, per_mutant_timeout: float, total_budget_sec: float, t0: float) -> MutationGateReport:
    if pool.run_baseline(test_targets, pytest_cb, per_mutant_timeout)[0] != 0:
        return _build_baseline_abort_report(rel_target, hotspots, len(mutants), min_kill_rate, round(time.perf_counter() - t0, 4))
    if not mutants:
        return _build_vacuous_pass_report(stg_dir, rel_target, hotspots, min_kill_rate, round(time.perf_counter() - t0, 4), executable_diff=False)
    mut_t0 = time.perf_counter()
    outcomes, budget_exhausted, err_msg = pool.evaluate_mutants(rel_target, mutants, test_targets, pytest_cb, per_mutant_timeout, total_budget_sec, mut_t0)
    rep = _build_final_gate_report(rel_target, hotspots, mutants, outcomes, budget_exhausted, min_kill_rate, round(time.perf_counter() - t0, 4))
    return rep.model_copy(update={"status": "FAIL", "passed": False, "message": f"Mutation Audit FAIL: {err_msg}"}) if err_msg is not None else rep


def run_full_module_audit(workspace_root: Path | str, target_rel_path: str, test_targets: Sequence[str], *, stage_dir: Optional[Path | str] = None, max_audit_mutants: int = 16, audit_workers: int = 4, min_kill_rate: float = 0.80, per_mutant_timeout: float = 20.0, total_budget_sec: float = 60.0, pool: Optional[SharedBaseNVMeWorkerPool] = None, run_pytest_fn: Optional[Callable[..., Tuple[int, float]]] = None, lane_id: Optional[str] = None, overlay_staging: bool = True) -> MutationGateReport:
    t0, ws_root = time.perf_counter(), Path(workspace_root).resolve()
    stg_dir, _ = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir) if (lane_id is not None or stage_dir is not None) else ((ws_root / ".staging").resolve(), None)
    rel_target, _pre, post_code, err_rep = _prepare_target_source(ws_root, stg_dir, target_rel_path, min_kill_rate, t0, overlay_staging=overlay_staging)
    if err_rep is not None or rel_target is None or post_code is None:
        return _sign_report_model(err_rep, ws_root, stg_dir, lane_id)  # type: ignore[arg-type]
    hotspots, mutants = select_hotspot_functions(post_code), generate_audit_mutants(rel_target, post_code, max_audit_mutants=max_audit_mutants)
    pytest_cb = run_pytest_fn or _run_pytest_fail_fast
    with (contextlib.nullcontext(pool) if pool is not None else SharedBaseNVMeWorkerPool(ws_root, stage_dir=stg_dir, workers=audit_workers, lane_id=lane_id, overlay_staging=overlay_staging)) as active_pool:
        rep = _execute_pool_audit(active_pool, stg_dir, rel_target, hotspots, mutants, test_targets, pytest_cb, min_kill_rate, per_mutant_timeout, total_budget_sec, t0)
    return _sign_report_model(rep, ws_root, stg_dir, lane_id)


def _format_multi_module_entry(rep: MutationGateReport, test_tgts: List[str], min_kill_rate: float) -> Dict[str, Any]:
    below = (rep.kill_rate < min_kill_rate) if (rep.mutants_total > 0 or not rep.passed) else False
    survivors = [{"mutant_id": o.mutant_id, "operator": o.operator, "function_name": o.function_name, "line_number": o.line_number} for o in rep.outcomes if not o.killed and not o.timed_out and not o.crashed]
    return {"target_file": rep.target_file, "test_targets": test_tgts, "status": rep.status, "kill_rate": rep.kill_rate, "mutants_killed": rep.mutants_killed, "mutants_total": rep.mutants_total, "mutants_survived": rep.mutants_survived, "elapsed_sec": rep.elapsed_sec, "below_threshold": below, "survivors": survivors}


def _build_multi_module_summary(modules_out: List[Dict[str, Any]], min_kill_rate: float, t0: float) -> Dict[str, Any]:
    below_list = [m["target_file"] for m in modules_out if m["below_threshold"]]
    passed = bool(modules_out) and not below_list and all(m["status"] == "PASS" for m in modules_out)
    return {"status": "PASS" if passed else "FAIL", "passed": passed, "elapsed_sec": round(time.perf_counter() - t0, 4), "min_kill_rate": float(min_kill_rate), "modules_total": len(modules_out), "modules_below_threshold": below_list, "modules": modules_out}


def _compute_stg_sha_for_report(stg_dir: Path, lane_id: Optional[str]) -> str:
    return compute_staging_manifest_sha256(stg_dir, exclude_lanes=(lane_id is None and stg_dir.name == ".staging")) if stg_dir.is_dir() else ""


def _sign_audit_summary(summary: Dict[str, Any], stg_dir: Path, ws_root: Path, lane_id: Optional[str]) -> Dict[str, Any]:
    return sign_report_payload("mut", summary, ws_root, _compute_stg_sha_for_report(stg_dir, lane_id))


def run_multi_module_audit(workspace_root: Path | str, module_specs: Sequence[Any], *, stage_dir: Optional[Path | str] = None, audit_workers: int = 4, max_audit_mutants: int = 12, min_kill_rate: float = 0.85, per_mutant_timeout: float = 20.0, total_budget_sec: float = 120.0, run_pytest_fn: Optional[Callable[..., Tuple[int, float]]] = None, lane_id: Optional[str] = None) -> Dict[str, Any]:
    t0, ws_root = time.perf_counter(), Path(workspace_root).resolve()
    stg_dir, _ = resolve_staging_dir(ws_root, lane_id=lane_id, staging_dir=stage_dir) if (lane_id is not None or stage_dir is not None) else ((ws_root / ".staging").resolve(), None)
    pytest_cb, modules_out = run_pytest_fn or _run_pytest_fail_fast, []
    with SharedBaseNVMeWorkerPool(ws_root, stage_dir=stg_dir, workers=audit_workers, lane_id=lane_id) as pool:
        mut_t0 = time.perf_counter()
        for spec in module_specs:
            rel_t, test_tgts = (str(spec["target_file"]), [str(t) for t in spec.get("test_targets", [])]) if isinstance(spec, dict) else (str(spec[0]), [str(t) for t in spec[1]])
            rep = run_full_module_audit(ws_root, rel_t, test_tgts, stage_dir=stg_dir, max_audit_mutants=max_audit_mutants, audit_workers=audit_workers, min_kill_rate=min_kill_rate, per_mutant_timeout=per_mutant_timeout, total_budget_sec=max(0.0, total_budget_sec - (time.perf_counter() - mut_t0)), pool=pool, run_pytest_fn=pytest_cb, lane_id=lane_id)
            modules_out.append(_format_multi_module_entry(rep, test_tgts, min_kill_rate))
    return _sign_audit_summary(_build_multi_module_summary(modules_out, min_kill_rate, t0), stg_dir, ws_root, lane_id)
