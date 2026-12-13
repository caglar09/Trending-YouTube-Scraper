"""Persistent MCP bearer credentials. Only the create response contains the secret."""
import hashlib
import hmac
import re
import secrets
import time
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from typing import Literal
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, insert, select

from .auth import COOKIE, authenticated, csrf
from .storage import mcp_tokens, revoked_mcp_tokens

router = APIRouter(prefix="/v1/mcp/tokens", tags=["MCP tokens"])
PUBLIC_FIELDS = (mcp_tokens.c.id, mcp_tokens.c.name, mcp_tokens.c.prefix, mcp_tokens.c.created_at)


class TokenSpec(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Token name must not be blank")
        return value


def token_digest(secret):
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def legacy_configured(store):
    return len(store.settings.mcp_token) >= 32


def mcp_enabled(store):
    if legacy_configured(store):
        return True
    with store.engine.connect() as c:
        return c.execute(select(mcp_tokens.c.id).limit(1)).scalar() is not None


def bearer_identity(store, authorization):
    if not authorization.startswith(b"Bearer ") or len(authorization) > 4096:
        return False
    secret = authorization[7:]
    if legacy_configured(store) and hmac.compare_digest(secret, store.settings.mcp_token.encode()):
        return {"id":"legacy-env","name":"Environment token"}
    try:
        value = secret.decode("ascii")
    except UnicodeDecodeError:
        return False
    if not re.fullmatch(r"trm_[A-Za-z0-9_-]{43}", value):
        return False
    with store.engine.connect() as c:
        row=c.execute(select(mcp_tokens.c.id,mcp_tokens.c.name).where(
            mcp_tokens.c.digest == token_digest(value))).mappings().one_or_none()
        return dict(row) if row else None


def valid_bearer(store,authorization):
    return bool(bearer_identity(store,authorization))


def require_admin(request, *, write=False):
    store = request.app.state.store
    # Enforce authentication even when an embedded/test application is created
    # without the global dashboard authentication middleware.
    if not authenticated(store, request.cookies.get(COOKIE)):
        raise HTTPException(401, "Sign in required")
    if write:
        csrf(request)
    return store


@router.get("")
def list_tokens(request: Request, status: Literal["all", "active", "revoked"] = "all"):
    store = require_admin(request)
    # One statement gives a consistent view while another admin revokes a token.
    from sqlalchemy import literal, null, union_all
    records = union_all(
        select(*PUBLIC_FIELDS, null().label("revoked_at"), literal("active").label("status"), literal(0).label("sort_group")),
        select(revoked_mcp_tokens.c.id, revoked_mcp_tokens.c.name, revoked_mcp_tokens.c.prefix,
               revoked_mcp_tokens.c.created_at, revoked_mcp_tokens.c.revoked_at,
               literal("revoked").label("status"), literal(1).label("sort_group"))
    ).subquery()
    with store.engine.connect() as c:
        rows = [{k: v for k, v in dict(x).items() if k != "sort_group"} for x in
                c.execute(select(records).order_by(records.c.sort_group, records.c.created_at.desc(),
                                                   records.c.id)).mappings()]
    active_count = sum(row["status"] == "active" for row in rows)
    legacy = legacy_configured(store)
    enabled = active_count > 0 or legacy
    return {"tokens": [row for row in rows if status == "all" or row["status"] == status],
            "active_count": active_count, "revoked_count": len(rows) - active_count,
            "legacy_configured": legacy, "enabled": enabled,
            "live_enabled": enabled and store.settings.mcp_live_enabled}


@router.post("", status_code=201)
def create_token(request: Request, spec: TokenSpec):
    store = require_admin(request, write=True)
    secret = "trm_" + secrets.token_urlsafe(32)
    row = {"id": str(uuid4()), "name": spec.name, "prefix": secret[:12],
           "created_at": int(time.time())}
    with store.engine.begin() as c:
        c.execute(insert(mcp_tokens).values(**row, digest=token_digest(secret)))
    return {**row, "status": "active", "revoked_at": None, "token": secret}


@router.post("/{token_id}/revoke")
def revoke_token(request: Request, token_id: UUID):
    store = require_admin(request, write=True)
    with store.engine.begin() as c:
        # The credential removal and metadata archive are a single transaction.
        # RETURNING avoids races with concurrent revocations.
        row = c.execute(delete(mcp_tokens).where(mcp_tokens.c.id == str(token_id))
                        .returning(*PUBLIC_FIELDS)).mappings().one_or_none()
        if row is None:
            if c.execute(select(revoked_mcp_tokens.c.id).where(
                    revoked_mcp_tokens.c.id == str(token_id))).scalar() is not None:
                return {"revoked": True}
            raise HTTPException(404, "Token not found")
        c.execute(insert(revoked_mcp_tokens).values(**dict(row), revoked_at=int(time.time())))
    return {"revoked": True}


@router.delete("/{token_id}")
def delete_token(request: Request, token_id: UUID):
    store = require_admin(request, write=True)
    with store.engine.begin() as c:
        result = c.execute(delete(revoked_mcp_tokens).where(revoked_mcp_tokens.c.id == str(token_id)))
        if result.rowcount != 1:
            if c.execute(select(mcp_tokens.c.id).where(
                    mcp_tokens.c.id == str(token_id))).scalar() is not None:
                raise HTTPException(409, "Revoke the active token before deleting it")
            raise HTTPException(404, "Token not found")
    return {"deleted": True}
