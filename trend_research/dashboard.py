"""Dashboard-specific history and on-demand collection; shares the existing Store."""
from dataclasses import replace
from secrets import compare_digest
from threading import Lock
from typing import Annotated, Literal
from uuid import uuid4, UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from .providers import BudgetExhausted, GoogleTrends, ProviderError, YouTube
from .presets import available_regions
from .mcp_tokens import mcp_enabled

router = APIRouter(prefix="/v1/dashboard", tags=["dashboard"])
# Single-process local API only. Persistent provider budget is shared with scheduler.
refresh_lock = Lock()


class Scope(BaseModel):
    source: Literal["youtube", "google_trends"] = "youtube"
    region: str = Field("US", pattern=r"^[A-Za-z]{2}$")
    kind: Literal["chart", "keyword", "trending"] = "chart"
    category: str = Field("0", pattern=r"^[0-9]{1,4}$")
    query: str = Field("", max_length=500)

    @field_validator("region")
    @classmethod
    def normalize_region(cls, value):
        return value.upper()

    @field_validator("query")
    @classmethod
    def trim_query(cls, value):
        return value.strip()

    @model_validator(mode="after")
    def check_scope(self):
        if self.source == "google_trends":
            if self.kind != "trending" or self.category != "0" or self.query:
                raise ValueError("Google Trends supports country-level trending only")
        elif self.kind == "trending" or bool(self.query) != (self.kind == "keyword"):
            raise ValueError("Choose a YouTube chart or a non-empty keyword")
        return self


class HistoryQuery(Scope):
    limit: int = Field(30, ge=1, le=100)
    offset: int = Field(0, ge=0, le=10000)


@router.get("/config")
def config(request: Request):
    settings = request.app.state.store.settings
    enabled = mcp_enabled(request.app.state.store)
    return {"countries": available_regions(request.app.state.store), "countries_by_source": {source:available_regions(request.app.state.store,source) for source in ("youtube","google_trends")}, "categories": settings.categories,
            "keywords": settings.keywords, "search_category": settings.search_category,
            "search_days": settings.search_days, "google_enabled": settings.google_enabled,
            "youtube_enabled": bool(settings.api_key),
            "refresh_enabled": bool(settings.auth_password or settings.dashboard_refresh_token),
            "mcp": {"enabled":enabled,"live_enabled":enabled and settings.mcp_live_enabled,"endpoint_path":"/mcp","transport":"Streamable HTTP","auth":"Bearer"},
            "retention_days": settings.retention_days,
            "interval_minutes": settings.interval_minutes}


@router.get("/snapshots")
def history(request: Request, scope: Annotated[HistoryQuery, Query()]):
    return request.app.state.store.history(**scope.model_dump())


@router.get("/snapshots/{batch_id}")
def snapshot(request: Request, batch_id: UUID):
    result = request.app.state.store.snapshot_detail(str(batch_id))
    if result is None:
        raise HTTPException(404, "Snapshot not found or expired")
    return result


@router.post("/refresh")
def refresh(request: Request, scope: Scope,
            token: Annotated[str | None, Header(alias="X-Refresh-Token")] = None):
    store = request.app.state.store
    settings = store.settings
    secret = settings.dashboard_refresh_token
    if not settings.auth_password:
        if not secret:
            raise HTTPException(503, "Configure authentication on the server first")
        if not token or not compare_digest(token.encode(), secret.encode()):
            raise HTTPException(401, "Invalid refresh token")
    return live_collect(store, scope)


def live_collect(store, scope):
    settings = store.settings
    if scope.region not in available_regions(store,scope.source):
        raise HTTPException(422, "Live refresh is limited to configured COUNTRIES")
    if scope.source == "youtube" and not settings.api_key:
        raise HTTPException(503, "YouTube API key is not configured")
    if scope.source == "google_trends" and not settings.google_enabled:
        raise HTTPException(503, "Google Trends is disabled")
    if not refresh_lock.acquire(blocking=False):
        raise HTTPException(409, "Another live refresh is already running")
    try:
        return collect_scope(store, scope)
    finally:
        refresh_lock.release()


def collect_scope(store, scope, *, run_id=None, max_pages=1):
    store.prune()
    # Live collection is intentionally one page to bound interactive latency and quota.
    settings = replace(store.settings, max_pages=max_pages)
    run_id, batch_id = run_id or store.start(), str(uuid4())
    provider = None
    counts = {"list": 0, "search": 0}
    status, errors = "failed", []
    try:
        if scope.source == "youtube":
            provider = YouTube(settings, reserve=store.reserve, block=store.block_provider)
            counts = provider.calls
            rows = (provider.chart(scope.region, scope.category) if scope.kind == "chart"
                    else provider.search(scope.region, scope.query, scope.category))
        else:
            provider = GoogleTrends(reserve=store.reserve, block=store.block_provider)
            rows = provider.trending(scope.region)
        store.save(run_id, **scope.model_dump(), rows=rows, batch_id=batch_id)
        status = "success"
    except Exception as exc:
        message = str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
        errors = [{**scope.model_dump(), "error": message}]
        code = 429 if isinstance(exc, BudgetExhausted) else 502 if isinstance(exc, ProviderError) else 500
        raise HTTPException(code, message) from None
    finally:
        try:
            if scope.source=="google_trends" and isinstance(getattr(provider,"calls",None),int):
                counts["google"]=provider.calls
            store.finish(run_id, status, errors, dict(counts))
        finally:
            if provider is not None:
                provider.close()
    return store.snapshot_detail(batch_id)
