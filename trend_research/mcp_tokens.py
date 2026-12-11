"""Persistent MCP bearer credentials. Only the create response contains the secret."""
import hashlib
import hmac
import re
import secrets
import time
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, insert, select

from .auth import COOKIE, authenticated, csrf
from .storage import mcp_tokens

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


def valid_bearer(store, authorization):
    if not authorization.startswith(b"Bearer ") or len(authorization) > 4096:
        return False
    secret = authorization[7:]
    if legacy_configured(store) and hmac.compare_digest(secret, store.settings.mcp_token.encode()):
        return True
    try:
        value = secret.decode("ascii")
    except UnicodeDecodeError:
        return False
    if not re.fullmatch(r"trm_[A-Za-z0-9_-]{43}", value):
        return False
    with store.engine.connect() as c:
        return c.execute(select(mcp_tokens.c.id).where(
            mcp_tokens.c.digest == token_digest(value))).scalar_one_or_none() is not None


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
def list_tokens(request: Request):
    store = require_admin(request)
    with store.engine.connect() as c:
        rows = [dict(x) for x in c.execute(select(*PUBLIC_FIELDS).order_by(
            mcp_tokens.c.created_at.desc(), mcp_tokens.c.id)).mappings()]
    return {"tokens": rows, "legacy_configured": legacy_configured(store),
            "enabled": bool(rows) or legacy_configured(store),
            "live_enabled": (bool(rows) or legacy_configured(store)) and store.settings.mcp_live_enabled}


@router.post("", status_code=201)
def create_token(request: Request, spec: TokenSpec):
    store = require_admin(request, write=True)
    secret = "trm_" + secrets.token_urlsafe(32)
    row = {"id": str(uuid4()), "name": spec.name, "prefix": secret[:12],
           "created_at": int(time.time())}
    with store.engine.begin() as c:
        c.execute(insert(mcp_tokens).values(**row, digest=token_digest(secret)))
    return {**row, "token": secret}


@router.delete("/{token_id}")
def revoke_token(request: Request, token_id: UUID):
    store = require_admin(request, write=True)
    with store.engine.begin() as c:
        result = c.execute(delete(mcp_tokens).where(mcp_tokens.c.id == str(token_id)))
        if result.rowcount != 1:
            raise HTTPException(404, "Token not found")
    return {"revoked": True}
