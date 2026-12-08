from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request

from .analysis import ApprovalRequired, derived, latest
from .config import load_settings
from .storage import Store
from .dashboard import router as dashboard_router
from .worker_api import router as worker_router


def create_app(settings=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(settings or load_settings())
        try:
            yield
        finally:
            app.state.store.close()

    app = FastAPI(title="YouTube Trend Research", version="0.1.0", lifespan=lifespan,
                  description="Research API with read-only queries and token-protected dashboard refresh. Sources remain separate.")

    @app.get("/health")
    def health(request: Request):
        store = request.app.state.store
        with store.engine.connect() as c:
            from sqlalchemy import text
            c.execute(text("SELECT 1"))
        return {"status": "ok", "derived_metrics_enabled": store.settings.derived_approved}

    @app.get("/v1/scopes")
    def scopes(request: Request):
        return request.app.state.store.scopes()

    @app.get("/v1/runs")
    def runs(request: Request, limit: int = Query(20, ge=1, le=100)):
        return request.app.state.store.latest_runs(limit)

    @app.get("/v1/youtube/videos")
    def videos(request: Request, region: str = Query("US", pattern="^[A-Za-z]{2}$"),
               kind: Literal["chart", "keyword"] = "chart", category: str = "0",
               keyword: str = Query("", max_length=500), limit: int = Query(50, ge=1, le=250)):
        return latest(request.app.state.store, "youtube", region, kind, category, keyword, limit)

    @app.get("/v1/google/trends")
    def trends(request: Request, region: str = Query("US", pattern="^[A-Za-z]{2}$"),
               limit: int = Query(50, ge=1, le=250)):
        return latest(request.app.state.store, "google_trends", region, "trending", limit=limit)

    @app.get("/v1/youtube/analytics")
    def analytics(request: Request, region: str = Query("US", pattern="^[A-Za-z]{2}$"),
                  kind: Literal["chart", "keyword"] = "chart", category: str = "0",
                  keyword: str = Query("", max_length=500), limit: int = Query(50, ge=1, le=250),
                  sort: Literal["velocity", "engagement"] = "velocity",
                  min_velocity: float | None = Query(None, ge=0),
                  max_subscribers: int | None = Query(None, ge=0)):
        try:
            return derived(request.app.state.store, region, kind, category, keyword, limit,
                           sort, min_velocity, max_subscribers)
        except ApprovalRequired as exc:
            raise HTTPException(403, str(exc)) from None

    app.include_router(dashboard_router)
    app.include_router(worker_router)
    return app


app = create_app()
