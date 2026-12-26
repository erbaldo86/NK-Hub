# [ROLE]: Opt-in zero-mock IDOR and access-guard scaffold templates for external app profiles.
"""Template opt-in IDOR & Access Guard zero-mock per app esterne (python, fullstack, node-ts)."""

from __future__ import annotations

from typing import Dict, Tuple

from _internal.nk_common.project_layout import _VALID_TEMPLATES

__all__ = ["build_idor_scaffold_files"]

_VALID_ISOLATIONS: Tuple[str, ...] = ("multi_user_rbac", "multi_tenant", "single_user_local")

_PY_GUARD_TEMPLATE = '''"""Guardia RBAC / Multi-Tenant con HMAC-SHA256, SQLite WAL e FastAPI."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

_VALID_ISOLATION_MODES = ("multi_user_rbac", "multi_tenant")


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    tenant_id: str
    role: str = "member"


class ResourceUpdateBody(BaseModel):
    title: str


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(raw: str) -> bytes:
    pad = "=" * ((4 - (len(raw) % 4)) % 4)
    return base64.urlsafe_b64decode((raw + pad).encode("ascii"))


def mint_access_token(
    user_id: str,
    tenant_id: str,
    *,
    role: str = "member",
    secret: str,
    ttl_seconds: int = 3600,
) -> str:
    uid = (user_id or "").strip()
    if not uid or not (secret or "").strip():
        raise ValueError("user_id and non-empty secret required")
    claims = {
        "sub": uid,
        "tid": (tenant_id or "default").strip() or "default",
        "role": (role or "member").strip() or "member",
        "exp": int(time.time()) + max(1, int(ttl_seconds)),
    }
    payload_json = json.dumps(claims, separators=(",", ":"), sort_keys=True)
    payload_b64 = _b64url_encode(payload_json.encode("utf-8"))
    sig_hex = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{payload_b64}.{sig_hex}"


def verify_access_token(token: str, *, secret: str) -> AuthContext:
    payload_b64, sep, sig_hex = (token or "").strip().partition(".")
    if not sep or not payload_b64 or not sig_hex or not (secret or "").strip():
        raise HTTPException(status_code=401, detail="authentication_required")
    expected_sig = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_sig, sig_hex):
        raise HTTPException(status_code=401, detail="authentication_required")
    try:
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=401, detail="authentication_required") from exc
    if not isinstance(claims, dict):
        raise HTTPException(status_code=401, detail="authentication_required")
    exp = claims.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or float(exp) <= time.time():
        raise HTTPException(status_code=401, detail="authentication_required")
    uid = str(claims.get("sub") or "").strip()
    if not uid:
        raise HTTPException(status_code=401, detail="authentication_required")
    tid = str(claims.get("tid") or "default").strip() or "default"
    role = str(claims.get("role") or "member").strip() or "member"
    return AuthContext(user_id=uid, tenant_id=tid, role=role)


def _connect_db(db_path: Union[str, Path]) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def open_wal_db(db_path: Union[str, Path]) -> sqlite3.Connection:
    conn = _connect_db(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS resources ("
        "id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, "
        "tenant_id TEXT NOT NULL, title TEXT NOT NULL)"
    )
    conn.commit()
    return conn


def assert_resource_access(
    actor: Optional[AuthContext],
    owner_id: str,
    tenant_id: str,
    isolation_mode: str = "multi_user_rbac",
) -> None:
    if isolation_mode not in _VALID_ISOLATION_MODES:
        raise ValueError(f"Invalid isolation_mode: {isolation_mode!r}")
    if actor is None or not actor.user_id.strip():
        raise HTTPException(status_code=401, detail="authentication_required")
    if isolation_mode == "multi_tenant" and actor.tenant_id != tenant_id:
        raise HTTPException(status_code=403, detail="cross_tenant_idor_forbidden")
    if actor.user_id != owner_id and actor.role != "admin":
        raise HTTPException(status_code=403, detail="cross_user_idor_forbidden")


def create_guarded_app(
    db_path: Union[str, Path],
    *,
    isolation_mode: str = "__ISOLATION__",
    auth_secret: Optional[str] = None,
) -> FastAPI:
    if isolation_mode not in _VALID_ISOLATION_MODES:
        raise ValueError(f"Invalid isolation_mode: {isolation_mode!r}")
    eff_secret = (
        (auth_secret or "").strip()
        or os.environ.get("NK_AUTH_SECRET", "").strip()
        or secrets.token_hex(32)
    )
    app = FastAPI(title="NK IDOR Guard")
    app.state.auth_secret = eff_secret
    with closing(open_wal_db(db_path)):
        pass

    def _require_actor(authorization: Optional[str] = Header(default=None)) -> AuthContext:
        raw = (authorization or "").strip()
        if not raw.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="authentication_required")
        return verify_access_token(raw[7:].strip(), secret=eff_secret)

    @app.get("/items/{item_id}")
    def read_item(item_id: str, actor: AuthContext = Depends(_require_actor)):
        with closing(_connect_db(db_path)) as conn:
            row = conn.execute(
                "SELECT id, owner_id, tenant_id, title FROM resources WHERE id = ?",
                (item_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="item_not_found")
        assert_resource_access(
            actor, row["owner_id"], row["tenant_id"], isolation_mode=isolation_mode
        )
        return dict(row)

    @app.put("/items/{item_id}")
    def update_item(
        item_id: str,
        body: ResourceUpdateBody,
        actor: AuthContext = Depends(_require_actor),
    ):
        with closing(_connect_db(db_path)) as conn:
            row = conn.execute(
                "SELECT id, owner_id, tenant_id, title FROM resources WHERE id = ?",
                (item_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="item_not_found")
            assert_resource_access(
                actor, row["owner_id"], row["tenant_id"], isolation_mode=isolation_mode
            )
            new_title = body.title.strip() or row["title"]
            if isolation_mode == "multi_tenant":
                conn.execute(
                    "UPDATE resources SET title = ? WHERE id = ? AND tenant_id = ?",
                    (new_title, item_id, row["tenant_id"]),
                )
            else:
                conn.execute(
                    "UPDATE resources SET title = ? WHERE id = ?", (new_title, item_id)
                )
            conn.commit()
        return {"id": item_id, "title": new_title}

    return app
'''

_PY_IDOR_TEST_TEMPLATE = '''"""Test zero-mock IDOR (HMAC Bearer + SQLite WAL + FastAPI)."""

from __future__ import annotations

import secrets
import sys
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_APP_ROOT = str(Path(__file__).resolve().parents[1])
if _APP_ROOT not in sys.path:
    sys.path.insert(0, _APP_ROOT)

from __IMPORT_MOD__ import create_guarded_app, mint_access_token, open_wal_db


@pytest.mark.nk_trace("R-SEC-IDOR")
def test_idor_isolation_enforced(tmp_path: Path) -> None:
    db_path = tmp_path / "idor_wal.sqlite3"
    secret = secrets.token_hex(24)
    with closing(open_wal_db(db_path)) as conn:
        conn.execute(
            "INSERT INTO resources (id, owner_id, tenant_id, title) "
            "VALUES ('doc-1', 'user-a', 'tenant-1', 'Privato A')"
        )
        conn.commit()
    app = create_guarded_app(
        db_path, isolation_mode="__ISOLATION__", auth_secret=secret
    )
    client = TestClient(app)

    assert client.get("/items/doc-1").status_code == 401
    assert client.get("/items/missing-id").status_code == 401
    spoof_hdr = {
        "X-User-Id": "user-a",
        "X-Tenant-Id": "tenant-1",
        "X-Role": "admin",
    }
    assert client.get("/items/doc-1", headers=spoof_hdr).status_code == 401
    bad_hdr = {"Authorization": "Bearer forged.token"}
    assert client.get("/items/doc-1", headers=bad_hdr).status_code == 401

    tok_b = mint_access_token("user-b", "tenant-1", secret=secret)
    tok_cross_adm = mint_access_token(
        "user-a", "tenant-2", role="admin", secret=secret
    )
    tok_a = mint_access_token("user-a", "tenant-1", secret=secret)

    hdr_b = {"Authorization": f"Bearer {tok_b}"}
    assert client.get("/items/doc-1", headers=hdr_b).status_code == 403
    put_res = client.put("/items/doc-1", json={"title": "Tampered"}, headers=hdr_b)
    assert put_res.status_code == 403
    expected_cross = 200 if "__ISOLATION__" != "multi_tenant" else 403
    hdr_cross = {"Authorization": f"Bearer {tok_cross_adm}"}
    assert client.get("/items/doc-1", headers=hdr_cross).status_code == expected_cross

    ok_res = client.get("/items/doc-1", headers={"Authorization": f"Bearer {tok_a}"})
    assert ok_res.status_code == 200 and ok_res.json()["title"] == "Privato A"
    with closing(open_wal_db(db_path)) as conn:
        row = conn.execute("SELECT title FROM resources WHERE id = 'doc-1'").fetchone()
        assert row["title"] == "Privato A"
'''

_TS_GUARD_TEMPLATE = """export interface AuthContext {
  userId: string;
  tenantId: string;
  role?: "member" | "admin";
}

export class AccessError extends Error {
  constructor(public readonly status: 401 | 403 | 404, message: string) {
    super(message);
  }
}

export function assertResourceAccess(
  actor: AuthContext | null | undefined,
  ownerId: string,
  tenantId: string,
  isolationMode: "multi_user_rbac" | "multi_tenant" = "__ISOLATION__",
): void {
  if (isolationMode !== "multi_user_rbac" && isolationMode !== "multi_tenant") {
    throw new Error("invalid_isolation_mode");
  }
  if (!actor || !actor.userId.trim()) {
    throw new AccessError(401, "authentication_required");
  }
  if (isolationMode === "multi_tenant" && actor.tenantId !== tenantId) {
    throw new AccessError(403, "cross_tenant_idor_forbidden");
  }
  if (actor.userId !== ownerId && actor.role !== "admin") {
    throw new AccessError(403, "cross_user_idor_forbidden");
  }
}
"""

_TS_IDOR_TEST_TEMPLATE = """import { describe, expect, it } from "vitest";
import { AccessError, assertResourceAccess } from "../src/auth/accessGuard";

// @nk-trace R-SEC-IDOR
describe("IDOR isolation guard", () => {
  it("blocks anonymous and cross-actor reads and allows owner", () => {
    try {
      assertResourceAccess(null, "u1", "t1");
      throw new Error("expected 401");
    } catch (err) {
      expect(err).toBeInstanceOf(AccessError);
      expect((err as AccessError).status).toBe(401);
    }
    try {
      assertResourceAccess({ userId: "u2", tenantId: "t1" }, "u1", "t1");
      throw new Error("expected 403");
    } catch (err) {
      expect((err as AccessError).status).toBe(403);
    }
    try {
      assertResourceAccess(
        { userId: "u1", tenantId: "t2", role: "admin" },
        "u1",
        "t1",
        "multi_tenant",
      );
      throw new Error("expected 403");
    } catch (err) {
      expect((err as AccessError).status).toBe(403);
    }
    expect(() =>
      assertResourceAccess({ userId: "u1", tenantId: "t1" }, "u1", "t1"),
    ).not.toThrow();
  });
});
"""


def build_idor_scaffold_files(
    template: str, data_isolation: str = "multi_user_rbac"
) -> Dict[str, str]:
    """Genera file auth/IDOR opt-in per python, fullstack o node-ts senza alterare i baseline di
    default.
    """
    if template not in _VALID_TEMPLATES:
        raise ValueError(f"Template non valido: '{template}'. Attesi: {_VALID_TEMPLATES}")
    raw_iso = str(data_isolation or "multi_user_rbac").strip() or "multi_user_rbac"
    if raw_iso not in _VALID_ISOLATIONS:
        raise ValueError(f"data_isolation non valida: '{raw_iso}'. Attese: {_VALID_ISOLATIONS}")
    if raw_iso == "single_user_local":
        return {}
    if template == "node-ts":
        return {
            "src/auth/accessGuard.ts": _TS_GUARD_TEMPLATE.replace("__ISOLATION__", raw_iso),
            "tests/idor_isolation.test.ts": _TS_IDOR_TEST_TEMPLATE,
        }
    prefix = "backend/" if template == "fullstack" else ""
    return {
        f"{prefix}src/auth/__init__.py": '"""Package isolamento e controllo accessi IDOR."""\n',
        f"{prefix}src/auth/access_guard.py": _PY_GUARD_TEMPLATE.replace("__ISOLATION__", raw_iso),
        f"{prefix}tests/test_idor_isolation.py": _PY_IDOR_TEST_TEMPLATE.replace(
            "__IMPORT_MOD__", "src.auth.access_guard"
        ).replace("__ISOLATION__", raw_iso),
    }
